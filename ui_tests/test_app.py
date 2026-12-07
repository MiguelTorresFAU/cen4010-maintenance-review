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


if __name__ == '__main__':
    unittest.main()
