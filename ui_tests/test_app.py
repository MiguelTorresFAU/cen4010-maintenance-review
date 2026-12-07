"""Drive the real app.py with Streamlit's AppTest against a temporary database. AI calls are disabled."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.helpers import SOURCE, build  # noqa: E402


class AppTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.folder.name, 'ui.sqlite3')
        self.env = build(self.db, real_clock=True)
        self.service = self.env.service
        self.case_a = self.service.submit_request(self.env.a, SOURCE, 'Unit A kitchen', 'Contact resident first')
        self.case_b = self.service.submit_request(self.env.b, 'The bathroom fan rattles loudly.', 'Unit B bath',
                                                  'Permission granted')
        patch = mock.patch.dict(os.environ, {'MAINTENANCE_DB': self.db, 'MAINTENANCE_DISABLE_AI': '1'})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(self.service.close)

    def app(self):
        app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30).run()
        self.assertFalse(app.exception)
        return app

    def sign_in(self, app, username, password=None):
        app.text_input(key='login_username').set_value(username)
        app.text_input(key='login_password').set_value(password or self.env.password)
        app.button(key='login_submit').click().run()
        self.assertFalse(app.exception)
        return app

    def texts(self, app):
        return ' '.join(str(element.value) for element in
                        [*app.markdown, *app.text, *app.caption, *app.title, *app.subheader, *app.success,
                         *app.info, *app.warning, *app.error])

    def case(self, case_id):
        return self.service.get_request(self.env.staff, case_id)

    def test_signed_out_sees_only_sign_in_and_no_role_selector(self):
        app = self.app()
        self.assertEqual(app.title[0].value, '🔧 Maintenance Requests')
        self.assertFalse(any(radio.label == 'View' for radio in app.radio))
        self.assertEqual(len(app.metric), 0)
        self.assertNotIn(SOURCE, self.texts(app))

    def test_wrong_password_is_rejected(self):
        app = self.sign_in(self.app(), 'staff_test', 'wrong-password-123')
        self.assertIn('incorrect', app.error[0].value)
        self.assertNotIn('token', app.session_state)

    def test_resident_registers_submits_with_explicit_entry_and_sees_only_own(self):
        app = self.app()
        app.text_input(key='reg_username').set_value('new_resident')
        app.text_input(key='reg_name').set_value('Fictional Newcomer')
        app.text_input(key='reg_password').set_value(self.env.password)
        app.text_input(key='reg_repeat').set_value(self.env.password)
        app.button(key='reg_submit').click().run()
        self.assertIn('Account created', app.success[0].value)
        self.sign_in(app, 'new_resident')
        self.assertIn('You have no requests yet.', self.texts(app))
        app.text_input(key='intake_location').set_value('Fictional hallway')
        app.text_area(key='intake_description').set_value('The hallway light flickers every evening.')
        app.button(key='intake_submit').click().run()
        self.assertIn('Choose an explicit entry preference.', self.texts(app))
        app.radio(key='intake_entry').set_value('No entry permission')
        app.button(key='intake_submit').click().run()
        self.assertIn('submitted', self.texts(app))
        options = app.selectbox(key='resident_selected').options
        self.assertEqual(len(options), 1)
        self.assertNotIn(SOURCE, self.texts(app))
        self.assertIn('Request submitted', self.texts(app))

    def test_staff_manual_failure_approval_and_resident_completion(self):
        app = self.sign_in(self.app(), 'staff_test')
        self.assertEqual(app.title[0].value, 'Staff workbench')
        app.selectbox(key='staff_selected').select(self.case_a).run()
        key = f'{self.case_a}_0'
        app.checkbox(key=f'simulate_failure_{key}').check()
        app.button(key=f'draft_button_{key}').click().run()
        self.assertIn('Drafting failed', self.texts(app))
        self.assertEqual(self.case(self.case_a)['ai_state'], 'Manual review needed')
        key = f'{self.case_a}_1'
        app.text_area(key=f'approve_summary_{key}').set_value('Resident reports a dripping kitchen sink.')
        app.text_input(key=f'approve_assignee_{key}').set_value('Fictional technician')
        app.checkbox(key=f'approve_verified_{key}').check()
        app.button(key=f'approve_submit_{key}').click().run()
        self.assertIn('Choose a staff-confirmed priority.', self.texts(app))
        app.selectbox(key=f'approve_priority_{key}').select('Routine')
        app.button(key=f'approve_submit_{key}').click().run()
        self.assertIn('approved and assigned', self.texts(app))
        self.assertEqual(self.case(self.case_a)['status'], 'Assigned')
        app.button(key=f'advance_button_{self.case_a}_2').click().run()
        self.assertIn('marked in progress', self.texts(app))
        app.button(key=f'advance_button_{self.case_a}_3').click().run()
        self.assertEqual(self.case(self.case_a)['status'], 'Completed')
        app.button(key='logout').click().run()
        self.assertNotIn('token', app.session_state)
        self.sign_in(app, 'resident_a')
        text = self.texts(app)
        self.assertIn('Marked completed', text)
        self.assertIn('Resident reports a dripping kitchen sink.', text)
        self.assertNotIn('rattles', text)

    def test_switching_requests_does_not_carry_review_inputs(self):
        app = self.sign_in(self.app(), 'staff_test')
        app.selectbox(key='staff_selected').select(self.case_a).run()
        first = f'{self.case_a}_0'
        app.text_area(key=f'approve_summary_{first}').set_value('EDITED FOR REQUEST A')
        app.checkbox(key=f'approve_verified_{first}').check()
        app.text_input(key=f'approve_assignee_{first}').set_value('Team A').run()
        app.selectbox(key='staff_selected').select(self.case_b).run()
        second = f'{self.case_b}_0'
        self.assertEqual(app.text_area(key=f'approve_summary_{second}').value, 'The bathroom fan rattles loudly.')
        self.assertFalse(app.checkbox(key=f'approve_verified_{second}').value)
        self.assertEqual(app.text_input(key=f'approve_assignee_{second}').value, '')
        app.button(key=f'approve_submit_{second}').click().run()
        self.assertIn('Complete the staff verification', self.texts(app))
        self.assertEqual(self.case(self.case_b)['status'], 'Needs review')
        self.assertEqual(self.case(self.case_a)['status'], 'Needs review')

    def test_sign_out_clears_widget_state_and_session(self):
        app = self.sign_in(self.app(), 'staff_test')
        token = app.session_state['token']
        app.text_input(key='f_search').set_value('kitchen').run()
        app.button(key='logout').click().run()
        self.assertNotIn('f_search', app.session_state)
        with self.assertRaises(PermissionError):
            self.service.whoami(token)
        self.assertEqual(app.title[0].value, '🔧 Maintenance Requests')

    def test_resident_never_reaches_staff_controls(self):
        app = self.sign_in(self.app(), 'resident_b')
        self.assertEqual(len(app.metric), 0)
        self.assertNotIn('Staff workbench', self.texts(app))
        self.assertNotIn(SOURCE, self.texts(app))
        self.assertFalse(any(button.key and button.key.startswith('approve_submit') for button in app.button))

    def staff_open(self, app, case_id):
        app.selectbox(key='staff_selected').select(case_id).run()
        self.assertFalse(app.exception)
        return app

    def switch_user(self, app, username):
        app.button(key='logout').click().run()
        return self.sign_in(app, username)

    def test_clarification_round_trip_blocks_then_allows_approval_to_completion(self):
        question = 'Is water still dripping when the tap is turned off?'
        answer = 'Yes, it keeps dripping into the cabinet even with the tap off.'
        app = self.staff_open(self.sign_in(self.app(), 'staff_test'), self.case_a)
        app.text_input(key=f'ask_text_{self.case_a}_0').set_value(question)
        app.button(key=f'ask_submit_{self.case_a}_0').click().run()
        self.assertIn('Question sent', self.texts(app))
        self.assertIn('Approval is blocked', self.texts(app))
        self.assertFalse(any(b.key and b.key.startswith('approve_submit') for b in app.button))
        self.assertEqual(app.metric[2].value, '1')  # Awaiting resident
        question_id = self.service.clarifications(self.env.staff, self.case_a)[0]['id']

        self.switch_user(app, 'resident_a')
        self.assertIn(question, self.texts(app))
        self.assertIn('waiting for your answer', self.texts(app))
        app.text_area(key=f'answer_text_{question_id}').set_value(answer)
        app.button(key=f'answer_submit_{question_id}').click().run()
        self.assertIn('Answer sent', self.texts(app))
        self.assertFalse(any(b.key == f'answer_submit_{question_id}' for b in app.button))

        self.switch_user(app, 'staff_test')
        self.staff_open(app, self.case_a)
        self.assertIn(answer, self.texts(app))
        key = f'{self.case_a}_2'
        app.text_area(key=f'approve_summary_{key}').set_value('Sink drips into the cabinet with the tap off.')
        app.selectbox(key=f'approve_priority_{key}').select('Routine')
        app.text_input(key=f'approve_assignee_{key}').set_value('Fictional technician')
        app.checkbox(key=f'approve_verified_{key}').check()
        app.button(key=f'approve_submit_{key}').click().run()
        self.assertIn('approved and assigned', self.texts(app))
        app.button(key=f'advance_button_{self.case_a}_3').click().run()
        app.button(key=f'advance_button_{self.case_a}_4').click().run()
        self.assertEqual(self.case(self.case_a)['status'], 'Completed')

        self.switch_user(app, 'resident_a')
        text = self.texts(app)
        for expected in (question, answer, 'Staff asked you a question', 'You answered a staff question',
                         'Marked completed'):
            self.assertIn(expected, text)

    def test_other_resident_never_sees_question_or_answer_form(self):
        self.service.ask_question(self.env.staff, self.case_a, 0, 'Is the cabinet floor wet or damaged?')
        app = self.sign_in(self.app(), 'resident_b')
        self.assertNotIn('cabinet floor', self.texts(app))
        self.assertFalse(any(b.key and b.key.startswith('answer_submit') for b in app.button))

    def test_withdraw_unblocks_staff_review(self):
        self.service.ask_question(self.env.staff, self.case_b, 0, 'Does the fan rattle all the time?')
        app = self.staff_open(self.sign_in(self.app(), 'staff_test'), self.case_b)
        app.button(key=f'withdraw_button_{self.case_b}_1').click().run()
        self.assertIn('withdrawn', self.texts(app))
        self.assertTrue(any(b.key == f'approve_submit_{self.case_b}_2' for b in app.button))

    def test_safety_answer_surfaces_warning_in_queue_and_workbench(self):
        self.service.ask_question(self.env.staff, self.case_b, 0, 'What does the noise sound like?')
        question_id = self.service.clarifications(self.env.staff, self.case_b)[0]['id']
        self.service.answer_question(self.env.b, self.case_b, question_id, 'There are sparks and a burning smell now.')
        app = self.staff_open(self.sign_in(self.app(), 'staff_test'), self.case_b)
        self.assertEqual(app.metric[6].value, '1')  # Open safety flags
        self.assertIn('Possible safety concern', self.texts(app))
        self.assertIsNone(self.case(self.case_b)['priority'])


if __name__ == '__main__':
    unittest.main()
