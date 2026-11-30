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


if __name__ == '__main__':
    unittest.main()
