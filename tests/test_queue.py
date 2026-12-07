"""Staff queue filters and counts, persistence across restarts, and the staff bootstrap CLI."""
import os
import tempfile
import unittest
from datetime import timedelta

import manage
from service import MaintenanceService
from tests.helpers import SOURCE, build


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.env = build()
        s, a, b, staff = self.env.service, self.env.a, self.env.b, self.env.staff
        self.leak = s.submit_request(a, SOURCE, 'Unit A kitchen', 'Contact resident first')
        self.env.clock.now += timedelta(hours=30)  # past the 24-hour review target and the 8-hour session limit
        b = self.env.b = s.login('resident_b', self.env.password)
        staff = self.env.staff = s.login('staff_test', self.env.password)
        self.gas = s.submit_request(b, 'I smell gas near the stove.', 'Unit B stove', 'No entry permission')
        self.fan = s.submit_request(b, 'The bathroom fan rattles 100% of the time.', 'Unit B bath', 'Permission granted')
        s.approve(staff, self.fan, 0, 'Fan rattles.', 'Urgent', 'Ventilation crew')

    def ids(self, **filters):
        return [row['id'] for row in self.env.service.queue(self.env.staff, **filters)]

    def test_counts(self):
        counts = self.env.service.queue_counts(self.env.staff)
        self.assertEqual(counts['Needs review'], 2)
        self.assertEqual(counts['Assigned'], 1)
        self.assertEqual(counts['Overdue'], 1)
        self.assertEqual(counts['Open safety flags'], 1)

    def test_overdue_listed_first_and_filtered(self):
        self.assertEqual(self.ids()[0], self.leak)
        self.assertEqual(self.ids(overdue_only=True), [self.leak])
        row = self.env.service.queue(self.env.staff, overdue_only=True)[0]
        self.assertTrue(row['overdue'])

    def test_status_priority_and_safety_filters(self):
        self.assertEqual(sorted(self.ids(statuses=['Needs review'])), sorted([self.leak, self.gas]))
        self.assertEqual(self.ids(priority='Urgent'), [self.fan])
        self.assertEqual(sorted(self.ids(priority='Not set')), sorted([self.leak, self.gas]))
        self.assertEqual(self.ids(safety_only=True), [self.gas])
        with self.assertRaises(ValueError):
            self.ids(statuses=['Archived'])

    def test_search_by_text_resident_assignee_and_id(self):
        self.assertEqual(self.ids(search='stove'), [self.gas])
        self.assertEqual(sorted(self.ids(search='Resident B')), sorted([self.gas, self.fan]))
        self.assertEqual(self.ids(search='ventilation'), [self.fan])
        self.assertEqual(self.ids(search=f'#{self.leak}')[0], self.leak)
        self.assertEqual(self.ids(search='100%'), [self.fan])
        self.assertEqual(self.ids(search='%'), [self.fan])  # literal %, not a wildcard matching everything
        self.assertEqual(self.ids(search="' OR 1=1 --"), [])


class PersistenceTests(unittest.TestCase):
    def test_accounts_cases_and_events_survive_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'maintenance.sqlite3')
            env = build(path)
            case = env.service.submit_request(env.a, SOURCE, 'Unit A', 'Contact resident first')
            env.service.approve(env.staff, case, 0, 'Reviewed', 'Routine', 'Tech')
            env.service.close()
            reopened = MaintenanceService(path, clock=env.clock)
            self.assertEqual(reopened.get_request(env.staff, case)['status'], 'Assigned')
            fresh = reopened.login('resident_a', env.password)
            self.assertEqual([r['id'] for r in reopened.my_requests(fresh)], [case])
            self.assertEqual(len(reopened.timeline(fresh, case)), 2)
            reopened.close()


class ManageCliTests(unittest.TestCase):
    def run_cli(self, path, answers, secrets_):
        output = []
        code = manage.create_staff(path, ask=lambda _: answers.pop(0), ask_secret=lambda _: secrets_.pop(0),
                                   out=output.append)
        return code, output

    def test_creates_staff_without_echoing_password(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'm.sqlite3')
            secret = 'fictional-' + os.urandom(6).hex()
            code, output = self.run_cli(path, ['New_Staff', 'Fictional Staff'], [secret, secret])
            self.assertEqual(code, 0)
            self.assertNotIn(secret, ' '.join(output))
            service = MaintenanceService(path)
            self.assertEqual(service.whoami(service.login('new_staff', secret))['role'], 'staff')
            service.close()

    def test_mismatched_or_weak_passwords_create_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'm.sqlite3')
            self.assertEqual(self.run_cli(path, ['staff_x', 'X'], ['first-password-1', 'second-password'])[0], 1)
            self.assertEqual(self.run_cli(path, ['staff_x', 'X'], ['short', 'short'])[0], 1)
            service = MaintenanceService(path)
            self.assertFalse(service.staff_exists())
            service.close()


if __name__ == '__main__':
    unittest.main()
