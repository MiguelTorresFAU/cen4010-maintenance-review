"""Clarification round trip: staff ask, only the owning resident answers, approval waits, AI sees answers as data."""
import os
import sqlite3
import tempfile
import unittest

from service import AccessDenied, AuthError, MaintenanceService, NotFound
from tests.helpers import GOOD_DRAFT, SOURCE, build, fake_client, recording_client
from workflow import MAX_QUESTIONS, validate_candidate

QUESTION = 'Is water still dripping when the tap is turned off?'
ANSWER = 'Yes, it keeps dripping into the cabinet even with the tap off.'
ANSWER_DRAFT = {'summary': 'Dripping under the kitchen sink continues with the tap off.',
                'evidence': ['Water is dripping beneath the kitchen sink.', 'keeps dripping into the cabinet'],
                'questions': []}


class ClarificationTests(unittest.TestCase):
    def setUp(self):
        self.env = build()
        self.service, self.staff, self.a, self.b = self.env.service, self.env.staff, self.env.a, self.env.b
        self.case = self.service.submit_request(self.a, SOURCE, 'Unit A kitchen', 'Contact resident first')

    def state(self):
        return self.service.get_request(self.staff, self.case)

    def ask(self, version=0, text=QUESTION):
        return self.service.ask_question(self.staff, self.case, version, text)

    def open_id(self):
        return next(q['id'] for q in self.service.clarifications(self.staff, self.case) if q['state'] == 'Open')

    def test_full_question_answer_review_complete_flow(self):
        self.assertEqual(self.ask(), 1)
        question_id = self.open_id()
        self.assertTrue(self.state()['awaiting_resident'])
        with self.assertRaisesRegex(ValueError, 'blocked'):
            self.service.approve(self.staff, self.case, 1, 'Leak', 'Routine', 'Tech')
        self.assertTrue(self.service.answer_question(self.a, self.case, question_id, ANSWER))
        case = self.state()
        self.assertEqual((case['version'], case['awaiting_resident'], case['status']), (2, False, 'Needs review'))
        self.assertEqual(self.service.approve(self.staff, self.case, 2, 'Sink drips with tap off.', 'Routine', 'Tech'), 3)
        self.service.advance(self.staff, self.case, 3, 'In progress')
        self.service.advance(self.staff, self.case, 4, 'Completed')
        staff_events = self.service.timeline(self.staff, self.case)
        self.assertEqual([e['action'] for e in staff_events],
                         ['Submitted', 'Clarification requested', 'Clarification answered', 'Approved and assigned',
                          'In progress', 'Completed'])
        self.assertEqual(staff_events[1]['actor_label'], 'Fictional Coordinator (staff)')
        self.assertEqual(staff_events[2]['actor_label'], 'Fictional Resident A (resident)')
        self.assertEqual(staff_events[2]['detail'], f'Question #{question_id}')
        self.assertEqual([s['step'] for s in self.service.timeline(self.a, self.case)],
                         ['Request submitted', 'Staff asked you a question', 'You answered a staff question',
                          'Reviewed by staff and assigned', 'Work started', 'Marked completed'])
        for token in (self.staff, self.a):  # both participants read the same immutable Q/A
            item = self.service.clarifications(token, self.case)[0]
            self.assertEqual((item['question'], item['answer'], item['state']), (QUESTION, ANSWER, 'Answered'))
        self.assertEqual(self.service.clarifications(self.staff, self.case)[0]['closed_by'], 'Fictional Resident A')
        self.assertNotIn('asked_by', self.service.clarifications(self.a, self.case)[0])

    def test_other_residents_cannot_read_or_answer(self):
        self.ask()
        question_id = self.open_id()
        with self.assertRaises(NotFound):
            self.service.clarifications(self.b, self.case)
        with self.assertRaises(NotFound):
            self.service.answer_question(self.b, self.case, question_id, 'Not my request.')
        other = self.service.submit_request(self.b, 'The bathroom fan rattles loudly.', 'Unit B bath', 'Permission granted')
        with self.assertRaises(NotFound):  # B's own case id with A's question id
            self.service.answer_question(self.b, other, question_id, 'Smuggled answer.')
        with self.assertRaises(NotFound):
            self.service.answer_question(self.a, self.case, 99999, 'Missing question.')
        self.assertEqual(self.service.clarifications(self.a, self.case)[0]['state'], 'Open')

    def test_wrong_roles_and_forged_identities_are_rejected(self):
        with self.assertRaises(AccessDenied):
            self.service.ask_question(self.a, self.case, 0, QUESTION)
        self.ask()
        question_id = self.open_id()
        with self.assertRaises(AccessDenied):
            self.service.answer_question(self.staff, self.case, question_id, 'Staff pretending to be resident.')
        with self.assertRaises(AccessDenied):
            self.service.withdraw_question(self.a, self.case, 1, question_id)
        for forged in (None, '', 'forged-token', {'role': 'resident', 'id': 2}, 2):
            with self.subTest(forged=forged), self.assertRaises(AuthError):
                self.service.answer_question(forged, self.case, question_id, 'Forged.')
        self.service.logout(self.a)
        with self.assertRaises(AuthError):
            self.service.answer_question(self.a, self.case, question_id, 'After sign-out.')
        self.assertEqual(self.state()['version'], 1)

    def test_duplicate_and_stale_answers_are_rejected(self):
        self.ask()
        first = self.open_id()
        self.service.answer_question(self.a, self.case, first, ANSWER)
        with self.assertRaisesRegex(ValueError, 'already answered'):
            self.service.answer_question(self.a, self.case, first, 'A second, different answer.')
        self.ask(version=2, text='Is the cabinet floor wet or damaged?')
        second = self.open_id()
        self.service.withdraw_question(self.staff, self.case, 3, second)
        with self.assertRaisesRegex(ValueError, 'already answered or withdrawn'):
            self.service.answer_question(self.a, self.case, second, 'Answer to a withdrawn question.')
        items = self.service.clarifications(self.a, self.case)
        self.assertEqual([(q['state'], q['answer']) for q in items], [('Answered', ANSWER), ('Withdrawn', None)])
        self.assertEqual(self.state()['version'], 4)

    def test_question_rules(self):
        with self.assertRaisesRegex(ValueError, '5 to 300'):
            self.ask(text='Why')
        with self.assertRaisesRegex(ValueError, '5 to 300'):
            self.ask(text='x' * 301)
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.ask(version=7)
        self.ask()
        with self.assertRaisesRegex(ValueError, 'already has an open question'):
            self.ask(version=1, text='A second open question?')
        with self.assertRaisesRegex(ValueError, '1 to 1000'):
            self.service.answer_question(self.a, self.case, self.open_id(), '   ')
        version = 1
        for number in range(MAX_QUESTIONS - 1):
            self.service.withdraw_question(self.staff, self.case, version, self.open_id())
            version = self.ask(version + 1, f'Follow-up question number {number}?')
        self.service.withdraw_question(self.staff, self.case, version, self.open_id())
        with self.assertRaisesRegex(ValueError, f'at most {MAX_QUESTIONS}'):
            self.ask(version + 1, 'One question too many?')

    def test_withdrawal_unblocks_manual_review(self):
        self.ask()
        self.service.withdraw_question(self.staff, self.case, 1, self.open_id())
        self.assertEqual(self.service.approve(self.staff, self.case, 2, 'Reviewed manually.', 'Routine', 'Tech'), 3)
        with self.assertRaisesRegex(ValueError, 'no longer waiting'):
            self.ask(version=3)

    def test_answer_clears_old_candidate_and_stales_old_versions(self):
        self.assertTrue(self.service.request_draft(self.staff, self.case, 0, fake_client(GOOD_DRAFT)))
        self.ask(version=1)
        self.service.answer_question(self.a, self.case, self.open_id(), ANSWER)
        case = self.state()
        self.assertEqual((case['candidate'], case['ai_state'], case['version']),
                         (None, 'Cleared after resident answer', 3))
        with self.assertRaisesRegex(ValueError, 'changed'):  # approval prepared before the answer
            self.service.approve(self.staff, self.case, 2, GOOD_DRAFT['summary'], 'Routine', 'Tech')
        self.assertFalse(self.service.request_draft(self.staff, self.case, 3, None))  # manual review still offered
        self.assertEqual(self.service.approve(self.staff, self.case, 4, 'Reviewed manually.', 'Routine', 'Tech'), 5)

    def test_draft_started_before_answer_cannot_save(self):
        self.ask()
        question_id = self.open_id()
        client, _ = recording_client(GOOD_DRAFT, during=lambda: self.service.answer_question(
            self.a, self.case, question_id, ANSWER))
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.service.request_draft(self.staff, self.case, 1, client)
        case = self.state()
        self.assertEqual((case['candidate'], case['version']), (None, 2))
        self.assertNotIn('AI candidate saved', [e['action'] for e in self.service.timeline(self.staff, self.case)])

    def test_drafting_receives_context_as_data_and_quotes_answers_with_provenance(self):
        self.ask()
        question_id = self.open_id()
        self.service.answer_question(self.a, self.case, question_id, ANSWER)
        client, prompts = recording_client(ANSWER_DRAFT)
        self.assertTrue(self.service.request_draft(self.staff, self.case, 2, client))
        data = prompts[0]['data']
        self.assertEqual(data['resident_report'], SOURCE)
        self.assertEqual(data['location'], 'Unit A kitchen')
        self.assertEqual(data['entry_preference_selected_by_resident'], 'Contact resident first')
        self.assertEqual(data['clarifications'], [{'question': QUESTION, 'resident_answer': ANSWER}])
        self.assertIn('untrusted', prompts[0]['task'])
        self.assertEqual(self.state()['evidence'],
                         [{'quote': 'Water is dripping beneath the kitchen sink.', 'sources': ['report']},
                          {'quote': 'keeps dripping into the cabinet', 'sources': [f'answer:{question_id}']}])
        case = self.state()
        self.assertEqual((case['status'], case['verified_summary'], case['assigned_to']), ('Needs review', None, None))

    def test_staff_question_text_is_not_valid_evidence(self):
        self.ask()
        self.service.answer_question(self.a, self.case, self.open_id(), ANSWER)
        quoting_staff = {**ANSWER_DRAFT, 'evidence': ['still dripping when the tap']}
        self.assertFalse(self.service.request_draft(self.staff, self.case, 2, fake_client(quoting_staff)))
        self.assertIn('validation failed', self.service.timeline(self.staff, self.case)[-1]['detail'])

    def test_open_question_answers_are_not_sent_before_they_exist(self):
        self.ask()
        client, prompts = recording_client(GOOD_DRAFT)
        self.assertTrue(self.service.request_draft(self.staff, self.case, 1, client))
        self.assertEqual(prompts[0]['data']['clarifications'], [])

    def test_answer_can_raise_but_never_clear_the_safety_prompt(self):
        self.ask()
        self.service.answer_question(self.a, self.case, self.open_id(), 'There is a burning smell and smoke near the outlet.')
        case = self.state()
        self.assertTrue(case['safety_flag'])
        self.assertIsNone(case['priority'])  # flag is a review prompt, not an automatic priority
        self.assertEqual(self.service.queue(self.staff, safety_only=True)[0]['id'], self.case)
        self.assertEqual(self.service.queue_counts(self.staff)['Open safety flags'], 1)
        self.ask(version=2, text='Is the outlet still warm to the touch?')
        self.service.answer_question(self.a, self.case, self.open_id(), 'No, it is fine now.')
        self.assertTrue(self.state()['safety_flag'])

    def test_queue_filter_and_count_for_awaiting_resident(self):
        other = self.service.submit_request(self.b, 'The bathroom fan rattles loudly.', 'Unit B bath', 'Permission granted')
        self.ask()
        self.assertEqual([r['id'] for r in self.service.queue(self.staff, awaiting_only=True)], [self.case])
        self.assertEqual(self.service.queue_counts(self.staff)['Awaiting resident'], 1)
        flags = {r['id']: r['awaiting_resident'] for r in self.service.queue(self.staff)}
        self.assertEqual(flags, {self.case: True, other: False})
        self.service.answer_question(self.a, self.case, self.open_id(), ANSWER)
        self.assertEqual(self.service.queue(self.staff, awaiting_only=True), [])
        self.assertEqual(self.service.queue_counts(self.staff)['Awaiting resident'], 0)


class ClarificationStorageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = os.path.join(self.folder.name, 'store.sqlite3')

    def test_questions_answers_persist_and_are_immutable(self):
        env = build(self.path, real_clock=True)
        case = env.service.submit_request(env.a, SOURCE, 'Unit A kitchen', 'Contact resident first')
        env.service.ask_question(env.staff, case, 0, QUESTION)
        question_id = env.service.clarifications(env.staff, case)[0]['id']
        env.service.answer_question(env.a, case, question_id, ANSWER)
        env.service.close()
        reopened = MaintenanceService(self.path)
        self.addCleanup(reopened.close)
        staff = reopened.login('staff_test', env.password)
        self.assertEqual(reopened.clarifications(staff, case)[0]['answer'], ANSWER)
        self.assertEqual(reopened.get_request(staff, case)['version'], 2)
        for statement in ("UPDATE clarification_questions SET question='edited'",
                          'DELETE FROM clarification_questions',
                          "UPDATE clarification_closures SET answer='edited'",
                          'DELETE FROM clarification_closures'):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                with reopened.db:
                    reopened.db.execute(statement)
        self.assertEqual(reopened.clarifications(staff, case)[0]['answer'], ANSWER)

    def test_database_rejects_answers_from_anyone_but_the_owner(self):
        env = build(self.path, real_clock=True)
        self.addCleanup(env.service.close)
        case = env.service.submit_request(env.a, SOURCE, 'Unit A kitchen', 'Contact resident first')
        env.service.ask_question(env.staff, case, 0, QUESTION)
        question_id = env.service.clarifications(env.staff, case)[0]['id']
        resident_b = env.service.db.execute("SELECT id FROM users WHERE username='resident_b'").fetchone()[0]
        with self.assertRaises(sqlite3.DatabaseError):
            with env.service.db:
                env.service.db.execute("INSERT INTO clarification_closures VALUES(?, 'answered', 'x', ?, 'now')",
                                       (question_id, resident_b))

    def test_existing_database_without_clarification_tables_is_migrated(self):
        env = build(self.path, real_clock=True)
        case = env.service.submit_request(env.a, SOURCE, 'Unit A kitchen', 'Contact resident first')
        env.service.db.executescript('DROP TABLE clarification_closures; DROP TABLE clarification_questions;')
        env.service.close()
        upgraded = MaintenanceService(self.path)
        self.addCleanup(upgraded.close)
        staff = upgraded.login('staff_test', env.password)
        self.assertEqual(upgraded.get_request(staff, case)['description'], SOURCE)
        self.assertEqual(upgraded.ask_question(staff, case, 0, QUESTION), 1)


if __name__ == '__main__':
    unittest.main()


class QuoteRuleTests(unittest.TestCase):
    """Live run: the model quoted a two-word location exactly and the old rule rejected the whole candidate."""
    SOURCES = {'report': SOURCE, 'location': 'Fictional location', 'answer:7': ANSWER}

    def draft(self, *evidence):
        return {'summary': 'Dripping under the kitchen sink.', 'evidence': list(evidence), 'questions': []}

    def test_report_quote_plus_exact_short_location_passes(self):
        provenance = validate_candidate(self.draft('Water is dripping beneath the kitchen sink.', 'Fictional location'),
                                        self.SOURCES)
        self.assertEqual([item['sources'] for item in provenance], [['report'], ['location']])

    def test_answer_quote_plus_exact_short_location_passes(self):
        validate_candidate(self.draft('keeps dripping into the cabinet', 'Fictional location'), self.SOURCES)

    def test_location_alone_never_grounds_a_candidate(self):
        for sources in (self.SOURCES, {**self.SOURCES, 'location': 'Unit A kitchen under the sink'}):
            with self.subTest(location=sources['location']), self.assertRaisesRegex(ValueError, 'report or a resident'):
                validate_candidate(self.draft(sources['location']), sources)

    def test_partial_or_unsupported_short_location_is_rejected(self):
        for quote in ('Fictional', 'location', 'fictional location', 'Fictional location ', 'Other location'):
            with self.subTest(quote=quote), self.assertRaisesRegex(ValueError, 'unsupported'):
                validate_candidate(self.draft('Water is dripping beneath the kitchen sink.', quote), self.SOURCES)

    def test_short_report_or_answer_quote_is_still_rejected(self):
        for quote in ('Water is', 'keeps dripping'):
            with self.subTest(quote=quote), self.assertRaisesRegex(ValueError, 'unsupported'):
                validate_candidate(self.draft('Water is dripping beneath the kitchen sink.', quote), self.SOURCES)

    def test_service_accepts_exact_short_location_and_shows_provenance(self):
        env = build()
        case = env.service.submit_request(env.a, SOURCE, 'Fictional location', 'Contact resident first')
        candidate = self.draft('Water is dripping beneath the kitchen sink.', 'Fictional location')
        self.assertTrue(env.service.request_draft(env.staff, case, 0, fake_client(candidate)))
        self.assertEqual(env.service.get_request(env.staff, case)['evidence'][1],
                         {'quote': 'Fictional location', 'sources': ['location']})
        other = env.service.submit_request(env.a, SOURCE, 'Fictional location', 'Contact resident first')
        self.assertFalse(env.service.request_draft(env.staff, other, 0, fake_client(self.draft('Fictional location'))))
        self.assertIsNone(env.service.get_request(env.staff, other)['candidate'])
        self.assertIn('report or a resident answer', env.service.timeline(env.staff, other)[-1]['detail'])

    def test_prompt_requires_report_or_answer_quote_and_makes_location_optional(self):
        env = build()
        case = env.service.submit_request(env.a, SOURCE, 'Fictional location', 'Contact resident first')
        client, prompts = recording_client(GOOD_DRAFT)
        env.service.request_draft(env.staff, case, 0, client)
        task = prompts[0]['task']
        self.assertIn('at least one quote of three or more words', task)
        self.assertIn('data.location is optional', task)
        self.assertIn('entry preference are context, not evidence; never quote them', task)

    def test_quoting_the_entry_preference_is_rejected(self):
        # Live 'vague' case quoted the entry choice; it is context for staff, not resident evidence.
        with self.assertRaisesRegex(ValueError, 'unsupported'):
            validate_candidate(self.draft('Water is dripping beneath the kitchen sink.', 'Contact resident first'),
                               self.SOURCES)
