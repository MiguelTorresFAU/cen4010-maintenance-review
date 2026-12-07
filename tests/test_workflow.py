"""Case workflow through the authenticated service: drafting, validation, approval, transitions, atomicity."""
import json
import unittest
from unittest import mock

from service import MaintenanceService
from tests.helpers import GOOD_DRAFT, SOURCE, build, fake_client
from workflow import safety_warning


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.env = build()
        self.service, self.staff = self.env.service, self.env.staff
        self.case = self.service.submit_request(self.env.a, SOURCE, 'Unit A kitchen', 'Contact resident first')

    def state(self):
        return self.service.get_request(self.staff, self.case)

    def test_manual_failure_path_to_completion(self):
        self.assertFalse(self.service.request_draft(self.staff, self.case, 0, None))
        self.assertEqual(self.state()['ai_state'], 'Manual review needed')
        self.service.approve(self.staff, self.case, 1, 'Resident reports a dripping sink.', 'Routine', 'Demo technician')
        self.service.advance(self.staff, self.case, 2, 'In progress')
        self.service.advance(self.staff, self.case, 3, 'Completed')
        self.assertEqual(self.state()['status'], 'Completed')
        actions = [e['action'] for e in self.service.timeline(self.staff, self.case)]
        self.assertEqual(actions, ['Submitted', 'AI drafting failed', 'Approved and assigned', 'In progress', 'Completed'])
        self.assertEqual([s['step'] for s in self.service.timeline(self.env.a, self.case)],
                         ['Request submitted', 'Reviewed by staff and assigned', 'Work started', 'Marked completed'])

    def test_valid_candidate_never_approves(self):
        self.assertTrue(self.service.request_draft(self.staff, self.case, 0, fake_client(GOOD_DRAFT)))
        case = self.state()
        self.assertEqual((case['status'], case['verified_summary'], case['assigned_to']), ('Needs review', None, None))
        self.assertEqual(case['candidate'], GOOD_DRAFT)
        self.assertEqual(case['description'], SOURCE)

    def test_invalid_candidates_fall_back_to_manual_review(self):
        invalid = [None, [], {'summary': 'Leak', 'evidence': ['a'], 'questions': []},
                   {'summary': 'Leak', 'evidence': [], 'questions': []},
                   {'summary': 'Leak', 'evidence': ['a broken pipe burst'], 'questions': []},
                   {'summary': 'Leak', 'evidence': ['Water is dripping beneath'], 'questions': [42]},
                   {**GOOD_DRAFT, 'priority': 'Urgent'}]
        for version, candidate in enumerate(invalid):
            with self.subTest(candidate=candidate):
                self.assertFalse(self.service.request_draft(self.staff, self.case, version, fake_client(candidate)))
                self.assertIn('validation failed', self.service.timeline(self.staff, self.case)[-1]['detail'])
        self.assertEqual(self.state()['status'], 'Needs review')
        self.assertIsNone(self.state()['candidate'])

    def test_failed_retry_keeps_prior_candidate(self):
        self.service.request_draft(self.staff, self.case, 0, fake_client(GOOD_DRAFT))
        self.assertFalse(self.service.request_draft(self.staff, self.case, 1, None))
        self.assertEqual(self.state()['candidate'], GOOD_DRAFT)
        self.assertEqual(self.state()['ai_state'], 'Retry failed; prior draft retained')
        self.assertIn('RuntimeError', self.service.timeline(self.staff, self.case)[-1]['detail'])

    def test_version_conflicts_reject_stale_writes(self):
        self.service.approve(self.staff, self.case, 0, 'Reviewed', 'Routine', 'Tech')
        for call in (lambda: self.service.approve(self.staff, self.case, 0, 'Other', 'Urgent', 'Other'),
                     lambda: self.service.request_draft(self.staff, self.case, 0, fake_client(GOOD_DRAFT)),
                     lambda: self.service.advance(self.staff, self.case, 0, 'In progress')):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual((self.state()['verified_summary'], self.state()['version']), ('Reviewed', 1))

    def test_case_changed_during_generation_is_not_overwritten(self):
        def approve_while_generating(**kwargs):
            self.service.approve(self.staff, self.case, 0, 'Approved meanwhile', 'Routine', 'Tech')
            return type('Response', (), {'text': json.dumps(GOOD_DRAFT)})()
        client = type('Client', (), {})()
        client.models = type('Models', (), {'generate_content': staticmethod(approve_while_generating)})()
        with self.assertRaises(ValueError):
            self.service.request_draft(self.staff, self.case, 0, client)
        self.assertEqual(self.state()['verified_summary'], 'Approved meanwhile')
        self.assertIsNone(self.state()['candidate'])

    def test_invalid_transitions_and_inputs(self):
        with self.assertRaises(ValueError):
            self.service.advance(self.staff, self.case, 0, 'Completed')
        with self.assertRaises(ValueError):
            self.service.advance(self.staff, self.case, 0, 'Archived')
        with self.assertRaises(ValueError):
            self.service.approve(self.staff, self.case, 0, 'Reviewed', None, 'Tech')
        with self.assertRaises(ValueError):
            self.service.approve(self.staff, self.case, 0, '   ', 'Routine', 'Tech')
        for description, location, entry in (('', 'Kitchen', 'Contact resident first'), ('Leak', 'Kitchen', None),
                                             ('Leak', 'Kitchen', 'Assumed'), ('x' * 2001, 'Kitchen', 'Permission granted'),
                                             ('Leak', 'y' * 121, 'Permission granted')):
            with self.subTest(description=description[:10], location=location[:10], entry=entry), \
                    self.assertRaises(ValueError):
                self.service.submit_request(self.env.a, description, location, entry)
        self.assertEqual(self.state()['version'], 0)

    def test_approval_records_attribution_and_edit_flag(self):
        self.service.request_draft(self.staff, self.case, 0, fake_client(GOOD_DRAFT))
        self.service.approve(self.staff, self.case, 1, 'Edited by staff.', 'Urgent', 'Plumbing team')
        event = self.service.timeline(self.staff, self.case)[-1]
        self.assertEqual(event['actor_label'], 'Fictional Coordinator (staff)')
        self.assertEqual(json.loads(event['detail']), {'priority': 'Urgent', 'assigned_to': 'Plumbing team',
                                                       'summary_edited': True})

    def test_state_change_and_event_are_atomic(self):
        with mock.patch.object(MaintenanceService, '_event', side_effect=RuntimeError('event write failed')):
            with self.assertRaises(RuntimeError):
                self.service.approve(self.staff, self.case, 0, 'Reviewed', 'Routine', 'Tech')
        case = self.state()
        self.assertEqual((case['status'], case['version'], case['verified_summary']), ('Needs review', 0, None))
        self.assertEqual(len(self.service.timeline(self.staff, self.case)), 1)

    def test_original_report_and_events_are_protected_in_database(self):
        import sqlite3
        for statement in ("UPDATE cases SET description='changed'", "UPDATE events SET action='edited'",
                          'DELETE FROM events'):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.DatabaseError):
                with self.service.db:
                    self.service.db.execute(statement)
        self.assertEqual(self.state()['description'], SOURCE)

    def test_safety_terms(self):
        self.assertFalse(safety_warning('The sink gasket needs replacement.'))
        self.assertTrue(safety_warning('There is a burning smell and sparking.'))
        case = self.service.submit_request(self.env.a, 'I smell gas near the stove.', 'Kitchen', 'No entry permission')
        self.assertTrue(self.service.get_request(self.staff, case)['safety_flag'])


if __name__ == '__main__':
    unittest.main()
