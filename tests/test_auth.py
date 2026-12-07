"""Accounts, password storage, sessions, and lockout."""
import unittest
from datetime import timedelta

import auth
from service import AuthError, MaintenanceService
from tests.helpers import build


class PasswordStorageTests(unittest.TestCase):
    def test_hashes_are_salted_and_verify(self):
        first, second = auth.hash_password('fictional-pass-1'), auth.hash_password('fictional-pass-1')
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith('scrypt$'))
        self.assertNotIn('fictional-pass-1', first)
        self.assertTrue(auth.verify_password('fictional-pass-1', first))
        self.assertFalse(auth.verify_password('fictional-pass-2', first))

    def test_malformed_hash_never_verifies(self):
        for stored in ('', 'plain', 'md5$1$1$1$00$00', None):
            self.assertFalse(auth.verify_password('anything-long', stored))

    def test_password_and_username_rules(self):
        with self.assertRaises(ValueError):
            auth.hash_password('short')
        for bad in ('ab', 'has space', 'UPPER!', 'x' * 33):
            with self.assertRaises(ValueError):
                auth.normalize_username(bad)
        self.assertEqual(auth.normalize_username('  Mixed.Case '), 'mixed.case')

    def test_database_stores_hashes_not_passwords_or_tokens(self):
        env = build()
        rows = env.service.db.execute('SELECT password_hash FROM users').fetchall()
        self.assertTrue(all(env.password not in row[0] for row in rows))
        stored = [row[0] for row in env.service.db.execute('SELECT token_hash FROM sessions')]
        self.assertNotIn(env.staff, stored)
        self.assertEqual(len(stored), 3)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.env = build()
        self.service = self.env.service

    def test_wrong_and_unknown_logins_give_same_error(self):
        with self.assertRaises(AuthError) as wrong:
            self.service.login('resident_a', 'not-the-password')
        with self.assertRaises(AuthError) as unknown:
            self.service.login('nobody_here', 'not-the-password')
        self.assertEqual(str(wrong.exception), str(unknown.exception))

    def test_username_is_case_insensitive_and_unique(self):
        self.assertEqual(self.service.whoami(self.service.login('RESIDENT_A', self.env.password))['username'], 'resident_a')
        with self.assertRaises(ValueError):
            self.service.register_resident('Resident_A', 'Copy', self.env.password)

    def test_lockout_after_repeated_failures(self):
        for _ in range(5):
            with self.assertRaises(AuthError):
                self.service.login('resident_b', 'wrong-password-x')
        with self.assertRaises(AuthError) as locked:
            self.service.login('resident_b', self.env.password)
        self.assertIn('Too many', str(locked.exception))
        self.env.clock.now += timedelta(minutes=6)
        self.assertTrue(self.service.login('resident_b', self.env.password))

    def test_logout_ends_session(self):
        self.service.logout(self.env.a)
        with self.assertRaises(AuthError):
            self.service.whoami(self.env.a)
        self.assertEqual(self.service.whoami(self.env.b)['role'], 'resident')

    def test_sessions_expire(self):
        self.env.clock.now += timedelta(hours=8, seconds=1)
        with self.assertRaises(AuthError):
            self.service.my_requests(self.env.a)

    def test_resident_registration_cannot_choose_role(self):
        with self.assertRaises(TypeError):
            self.service.register_resident('sneaky', 'Sneaky', self.env.password, role='staff')
        self.service.register_resident('plain_user', 'Plain', self.env.password)
        token = self.service.login('plain_user', self.env.password)
        self.assertEqual(self.service.whoami(token)['role'], 'resident')

    def test_database_rejects_unknown_roles(self):
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            with self.service.db:
                self.service.db.execute("INSERT INTO users(username, display_name, role, password_hash, created_at) "
                                        "VALUES('admin_x', 'X', 'admin', 'scrypt$', 'now')")


if __name__ == '__main__':
    unittest.main()
