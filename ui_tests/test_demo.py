"""Exercise the normal entry point in an isolated temporary copy."""
from pathlib import Path
import shutil
import tempfile
import unittest
from streamlit.testing.v1 import AppTest


class DemoTests(unittest.TestCase):
    def test_manual_failure_approval_and_completion(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            for name in ('app.py', 'workflow.py'):
                shutil.copy(root / name, Path(folder) / name)
            app = AppTest.from_file(str(Path(folder) / 'app.py'), default_timeout=20).run()
            self.assertFalse(app.exception)
            app.text_input[0].set_value('Fictional kitchen')
            app.text_area[0].set_value('Water is dripping beneath the kitchen sink. It started this morning.')
            app.button[0].click().run()
            self.assertTrue(app.success)
            app.sidebar.radio[0].set_value('Staff workbench').run()
            app.checkbox[0].check()
            app.button[0].click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.info)
            app.text_input[0].set_value('Demo technician')
            app.selectbox[1].select('Routine')
            app.checkbox[-1].check()
            app.button[-1].click().run()
            self.assertIn('Assigned', app.subheader[0].value)
            app.button[0].click().run()
            self.assertIn('In progress', app.subheader[0].value)
            app.button[0].click().run()
            self.assertIn('Completed', app.subheader[0].value)
            app.sidebar.radio[0].set_value('Resident status').run()
            self.assertFalse(app.exception)
            self.assertIn('Completed', app.subheader[0].value)


if __name__ == '__main__':
    unittest.main()
