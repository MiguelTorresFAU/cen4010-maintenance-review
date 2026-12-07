"""Authorization at the service layer: ownership isolation, role checks, spoofing, and logged-out denial."""
import unittest

from service import AccessDenied, AuthError, NotFound
from tests.helpers import GOOD_DRAFT, SOURCE, build, fake_client


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.env = build()
        self.service = self.env.service
        self.case_a = self.service.submit_request(self.env.a, SOURCE, 'Unit A kitchen', 'Contact resident first')

    def calls(self, token):
        """Every public operation that needs a session, with plausible arguments."""
        s, c = self.service, self.case_a
        return {
            'whoami': lambda: s.whoami(token),
            'submit_request': lambda: s.submit_request(token, SOURCE, 'Kitchen', 'Contact resident first'),
            'my_requests': lambda: s.my_requests(token),
            'get_request': lambda: s.get_request(token, c),
            'timeline': lambda: s.timeline(token, c),
            'queue': lambda: s.queue(token),
            'queue_counts': lambda: s.queue_counts(token),
            'request_draft': lambda: s.request_draft(token, c, 0, None),
            'approve': lambda: s.approve(token, c, 0, 'Summary', 'Routine', 'Tech'),
            'advance': lambda: s.advance(token, c, 0, 'In progress'),
            'clarifications': lambda: s.clarifications(token, c),
            'ask_question': lambda: s.ask_question(token, c, 0, 'Is the leak still active?'),
            'answer_question': lambda: s.answer_question(token, c, 1, 'Yes, still dripping.'),
            'withdraw_question': lambda: s.withdraw_question(token, c, 0, 1),
        }

    def test_every_session_operation_is_covered_by_these_checks(self):
        public = {name for name, value in vars(type(self.service)).items() if not name.startswith('_') and callable(value)}
        no_session = {'register_resident', 'create_staff_account', 'staff_exists', 'login', 'logout', 'close'}
        self.assertEqual(public - no_session, set(self.calls(None)))

    def test_logged_out_and_forged_tokens_are_denied_everywhere(self):
        forged = [None, '', 'not-a-session', 1, {'role': 'staff', 'id': 1}, ('staff',), self.env.staff + 'x']
        for token in forged:
            for name, call in self.calls(token).items():
                with self.subTest(token=token, call=name), self.assertRaises(AuthError):
                    call()
        self.assertEqual(self.service.get_request(self.env.staff, self.case_a)['version'], 0)

    def test_signed_out_token_is_denied(self):
        self.service.logout(self.env.staff)
        for name, call in self.calls(self.env.staff).items():
            with self.subTest(call=name), self.assertRaises(AuthError):
                call()

    def test_resident_cannot_read_another_residents_request(self):
        for call in (lambda: self.service.get_request(self.env.b, self.case_a),
                     lambda: self.service.timeline(self.env.b, self.case_a)):
            with self.assertRaises(NotFound) as foreign:
                call()
        with self.assertRaises(NotFound) as missing:
            self.service.get_request(self.env.b, 9999)
        self.assertEqual(str(foreign.exception), str(missing.exception))
        self.assertEqual(self.service.my_requests(self.env.b), [])
        self.assertEqual([r['id'] for r in self.service.my_requests(self.env.a)], [self.case_a])

    def test_resident_cannot_use_staff_operations(self):
        staff_only = ('queue', 'queue_counts', 'request_draft', 'approve', 'advance')
        for name in staff_only:
            with self.subTest(call=name), self.assertRaises(AccessDenied):
                self.calls(self.env.a)[name]()
        case = self.service.get_request(self.env.staff, self.case_a)
        self.assertEqual((case['status'], case['version'], case['ai_state']), ('Needs review', 0, 'Not requested'))

    def test_staff_cannot_submit_as_resident(self):
        with self.assertRaises(AccessDenied):
            self.service.submit_request(self.env.staff, SOURCE, 'Kitchen', 'Contact resident first')
        with self.assertRaises(AccessDenied):
            self.service.my_requests(self.env.staff)

    def test_owner_is_taken_from_session_not_arguments(self):
        with self.assertRaises(TypeError):
            self.service.submit_request(self.env.b, SOURCE, 'Kitchen', 'Contact resident first', resident_id=1)
        case_b = self.service.submit_request(self.env.b, SOURCE, 'Unit B', 'Permission granted')
        self.assertEqual(self.service.get_request(self.env.staff, case_b)['resident_name'], 'Fictional Resident B')

    def test_resident_view_hides_internal_fields(self):
        self.service.request_draft(self.env.staff, self.case_a, 0, fake_client(GOOD_DRAFT))
        view = self.service.get_request(self.env.a, self.case_a)
        for hidden in ('draft', 'candidate', 'ai_state', 'assigned_to', 'resident_id', 'version'):
            self.assertNotIn(hidden, view)
        steps = [item['step'] for item in self.service.timeline(self.env.a, self.case_a)]
        self.assertEqual(steps, ['Request submitted'])
        staff_actions = [item['action'] for item in self.service.timeline(self.env.staff, self.case_a)]
        self.assertEqual(staff_actions, ['Submitted', 'AI candidate saved'])

    def test_session_ended_during_generation_cannot_write(self):
        from types import SimpleNamespace
        import json
        for result in (GOOD_DRAFT, RuntimeError('service down')):
            token = self.service.login('staff_test', self.env.password)

            def generate(**kwargs):
                self.service.logout(token)
                if isinstance(result, Exception):
                    raise result
                return SimpleNamespace(text=json.dumps(result))
            client = SimpleNamespace(models=SimpleNamespace(generate_content=generate))
            with self.subTest(result=result), self.assertRaises(AuthError):
                self.service.request_draft(token, self.case_a, 0, client)
        case = self.service.get_request(self.env.staff, self.case_a)
        self.assertEqual((case['version'], case['candidate'], case['ai_state']), (0, None, 'Not requested'))
        self.assertEqual(len(self.service.timeline(self.env.staff, self.case_a)), 1)

    def test_non_numeric_case_ids_are_not_found(self):
        for bad in ('1 OR 1=1', None, '', 'abc'):
            with self.subTest(case_id=bad), self.assertRaises(NotFound):
                self.service.get_request(self.env.staff, bad)


if __name__ == '__main__':
    unittest.main()
