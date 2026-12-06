import unittest
from workflow import Workflow


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.store = Workflow(':memory:')
        self.case_id = self.store.create('Water is dripping beneath the kitchen sink.', 'Demo kitchen', 'Contact resident first')

    def test_complete_manual_workflow(self):
        self.store.save_draft(self.case_id, 0)
        self.store.approve(self.case_id, 1, 'Resident reports a dripping sink.', 'Routine', 'Demo technician')
        self.store.advance(self.case_id, 2, 'In progress')
        self.store.advance(self.case_id, 3, 'Completed')
        self.assertEqual(self.store.get(self.case_id)['status'], 'Completed')
        self.assertEqual(len(self.store.history(self.case_id)), 5)

    def test_ai_never_approves(self):
        self.store.save_draft(self.case_id, 0, {'summary': 'Resident reports dripping water.', 'evidence': ['Water is dripping'], 'questions': []})
        self.assertEqual(self.store.get(self.case_id)['status'], 'Needs review')

    def test_unsupported_quote_rejected_without_state_change(self):
        with self.assertRaises(ValueError):
            self.store.save_draft(self.case_id, 0, {'summary': 'A broken pipe', 'evidence': ['broken pipe'], 'questions': []})
        self.assertEqual(self.store.get(self.case_id)['version'], 0)

    def test_duplicate_approval_rejected(self):
        self.store.approve(self.case_id, 0, 'Drip', 'Routine', 'Demo technician')
        with self.assertRaises(ValueError):
            self.store.approve(self.case_id, 0, 'Different', 'Urgent', 'Other')
        self.assertEqual(self.store.get(self.case_id)['verified_summary'], 'Drip')

    def test_cannot_complete_before_assignment(self):
        with self.assertRaises(ValueError):
            self.store.advance(self.case_id, 0, 'Completed')
        self.assertEqual(self.store.get(self.case_id)['status'], 'Needs review')

    def test_empty_and_missing_entry_rejected(self):
        with self.assertRaises(ValueError):
            self.store.create('', 'Demo', 'Contact resident first')
        with self.assertRaises(ValueError):
            self.store.create('Leak', 'Demo', 'Assumed')

    def test_stale_ai_cannot_overwrite_approved_case(self):
        self.store.approve(self.case_id, 0, 'Reviewed', 'Routine', 'Demo tech')
        with self.assertRaises(ValueError):
            self.store.save_draft(self.case_id, 0)
        self.assertEqual(self.store.get(self.case_id)['status'], 'Assigned')

class DraftRegressionTests(unittest.TestCase):
    def setUp(self):
        self.store = Workflow(':memory:')
        self.case_id = self.store.create('Water is dripping beneath the kitchen sink.', 'Demo kitchen', 'Contact resident first')
        self.draft = {'summary': 'Resident reports dripping water.', 'evidence': ['Water is dripping'], 'questions': []}

    def test_failed_retry_preserves_candidate(self):
        self.store.save_draft(self.case_id, 0, self.draft)
        self.assertFalse(self.store.request_draft(self.case_id, 1, None))
        import json
        self.assertEqual(json.loads(self.store.get(self.case_id)['draft']), self.draft)
        self.assertIn('RuntimeError', self.store.history(self.case_id)[-1]['detail'])

    def test_orchestrator_rejects_invalid_candidates(self):
        from types import SimpleNamespace
        import json
        invalid = [
            None,
            {'summary': 'Leak', 'evidence': ['a'], 'questions': []},
            {'summary': 'Leak', 'evidence': [], 'questions': []},
            {'summary': 'Leak', 'evidence': ['Water is dripping'], 'questions': [42]},
            {'summary': 'Leak', 'evidence': ['Water is dripping'], 'questions': [], 'priority': 'Urgent'},
        ]
        version = 0
        for candidate in invalid:
            with self.subTest(candidate=candidate):
                client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: SimpleNamespace(text=json.dumps(candidate))))
                self.assertFalse(self.store.request_draft(self.case_id, version, client))
                self.assertEqual(self.store.get(self.case_id)['status'], 'Needs review')
                self.assertIn('validation failed', self.store.history(self.case_id)[-1]['detail'])
                version += 1

    def test_priority_requires_explicit_value(self):
        with self.assertRaises(ValueError):
            self.store.approve(self.case_id, 0, 'Reviewed', None, 'Demo tech')
        self.assertEqual(self.store.get(self.case_id)['version'], 0)

    def test_safety_terms_and_false_positive(self):
        from workflow import safety_warning
        self.assertFalse(safety_warning('The sink gasket needs replacement.'))
        self.assertTrue(safety_warning('There is a burning smell and sparking.'))

    def test_stale_valid_candidate_is_rejected(self):
        self.store.approve(self.case_id, 0, 'Reviewed', 'Routine', 'Demo tech')
        with self.assertRaises(ValueError):
            self.store.save_draft(self.case_id, 0, self.draft)


if __name__ == '__main__':
    unittest.main()
