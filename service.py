"""Authenticated service layer for the maintenance workflow.

Trust boundary: every public operation takes an opaque session token. The service hashes it, looks the
session up in SQLite, and loads the user id and role from the users table. Callers never supply a role,
a user id, or a resident id, so they cannot claim another identity by passing a dictionary or a number.
Ownership and role checks happen here, below the UI, so a bypassed or modified screen gains nothing.
"""
import hashlib
import json
import secrets
import sqlite3
from collections import namedtuple
from datetime import datetime, timedelta, timezone

import auth
from workflow import ENTRY_CHOICES, NEXT_STATUS, PRIORITIES, STATUSES, generate_draft, safety_warning, validate_candidate


class AuthError(PermissionError):
    """No valid session: missing, unknown, expired, or signed out."""


class AccessDenied(PermissionError):
    """Signed in, but this role may not perform the operation."""


class NotFound(LookupError):
    """The request does not exist or belongs to another resident (deliberately indistinguishable)."""


SESSION_TTL = timedelta(hours=8)
LOCK_AFTER, LOCK_FOR = 5, timedelta(minutes=5)
REVIEW_TARGET = timedelta(hours=24)
RESIDENT_LABELS = {
    'Submitted': 'Request submitted',
    'Approved and assigned': 'Reviewed by staff and assigned',
    'In progress': 'Work started',
    'Completed': 'Marked completed',
}
_Principal = namedtuple('_Principal', 'id username display_name role')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('resident', 'staff')), password_hash TEXT NOT NULL,
    failed_logins INTEGER NOT NULL DEFAULT 0, locked_until TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY, resident_id INTEGER NOT NULL REFERENCES users(id),
    description TEXT NOT NULL, location TEXT NOT NULL, entry_permission TEXT NOT NULL,
    status TEXT NOT NULL, draft TEXT, verified_summary TEXT, priority TEXT, assigned_to TEXT,
    safety_flag INTEGER NOT NULL, created_at TEXT NOT NULL, due_at TEXT NOT NULL,
    ai_state TEXT NOT NULL DEFAULT 'Not requested', version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id),
    actor_id INTEGER REFERENCES users(id), actor_label TEXT NOT NULL, action TEXT NOT NULL,
    time TEXT NOT NULL, detail TEXT NOT NULL, resident_visible INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS cases_by_resident ON cases(resident_id);
CREATE INDEX IF NOT EXISTS events_by_case ON events(case_id);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
    BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
    BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS original_report_immutable
    BEFORE UPDATE OF resident_id, description, location, entry_permission, created_at ON cases
    BEGIN SELECT RAISE(ABORT, 'the original report is immutable'); END;
'''


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class MaintenanceService:
    def __init__(self, database, clock=None):
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.db = sqlite3.connect(database, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys = ON')
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def _iso(self, moment=None):
        # Fixed-width UTC timestamps keep SQL string comparisons (expiry, overdue) chronological.
        return (moment or self.clock()).astimezone(timezone.utc).isoformat(timespec='microseconds')

    # ----- accounts and sessions -------------------------------------------------------------

    def register_resident(self, username, display_name, password):
        """Public self-registration. The role is fixed here; callers cannot request another one."""
        return self._create_user(username, display_name, password, 'resident')

    def create_staff_account(self, username, display_name, password):
        """Used by the local CLI (manage.py create-staff). The Streamlit app never calls it."""
        return self._create_user(username, display_name, password, 'staff')

    def _create_user(self, username, display_name, password, role):
        username = auth.normalize_username(username)
        name = auth.check_display_name(display_name)
        password_hash = auth.hash_password(password)
        try:
            with self.db:
                cursor = self.db.execute(
                    'INSERT INTO users(username, display_name, role, password_hash, created_at) VALUES(?,?,?,?,?)',
                    (username, name, role, password_hash, self._iso()))
        except sqlite3.IntegrityError:
            raise ValueError('That username is not available.') from None
        return cursor.lastrowid

    def staff_exists(self):
        return self.db.execute("SELECT 1 FROM users WHERE role='staff' LIMIT 1").fetchone() is not None

    def login(self, username, password):
        failure = AuthError('Username or password is incorrect.')
        try:
            username = auth.normalize_username(username)
        except ValueError:
            auth.verify_password(str(password), auth.DUMMY_HASH)
            raise failure from None
        row = self.db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
        if row is None:
            auth.verify_password(str(password), auth.DUMMY_HASH)
            raise failure
        now = self.clock()
        if row['locked_until'] and datetime.fromisoformat(row['locked_until']) > now:
            raise AuthError('Too many failed sign-ins. Wait a few minutes and try again.')
        if not auth.verify_password(password, row['password_hash']):
            failures = row['failed_logins'] + 1
            locked_until = self._iso(now + LOCK_FOR) if failures >= LOCK_AFTER else None
            with self.db:
                self.db.execute('UPDATE users SET failed_logins=?, locked_until=? WHERE id=?',
                                (0 if locked_until else failures, locked_until, row['id']))
            raise failure
        token = secrets.token_urlsafe(32)
        with self.db:
            self.db.execute('UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=?', (row['id'],))
            self.db.execute('DELETE FROM sessions WHERE expires_at <= ?', (self._iso(now),))
            self.db.execute('INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES(?,?,?,?)',
                            (_digest(token), row['id'], self._iso(now), self._iso(now + SESSION_TTL)))
        return token

    def logout(self, token):
        if isinstance(token, str) and token:
            with self.db:
                self.db.execute('DELETE FROM sessions WHERE token_hash=?', (_digest(token),))

    def whoami(self, token):
        user = self._authenticate(token)
        return {'username': user.username, 'display_name': user.display_name, 'role': user.role}

    def _authenticate(self, token):
        if not isinstance(token, str) or not token:
            raise AuthError('Sign in to continue.')
        row = self.db.execute(
            'SELECT u.id, u.username, u.display_name, u.role, s.expires_at FROM sessions s '
            'JOIN users u ON u.id = s.user_id WHERE s.token_hash=?', (_digest(token),)).fetchone()
        if row is None or datetime.fromisoformat(row['expires_at']) <= self.clock():
            raise AuthError('Your session has ended. Sign in again.')
        return _Principal(row['id'], row['username'], row['display_name'], row['role'])

    def _require(self, token, role):
        user = self._authenticate(token)
        if user.role != role:
            raise AccessDenied(f'{role.capitalize()} access is required.')
        return user

    # ----- shared helpers ----------------------------------------------------------------------

    def _event(self, case_id, user, action, detail='', resident_visible=False, label=None):
        actor_label = label or f'{user.display_name} ({user.role})'
        self.db.execute('INSERT INTO events(case_id, actor_id, actor_label, action, time, detail, resident_visible) '
                        'VALUES(?,?,?,?,?,?,?)',
                        (case_id, user.id if user else None, actor_label, action, self._iso(), detail, int(resident_visible)))

    def _case_for(self, user, case_id):
        """Load a case the principal may see. Missing and foreign cases raise the same NotFound."""
        try:
            case_id = int(case_id)
        except (TypeError, ValueError):
            raise NotFound('Request not found.') from None
        sql = ('SELECT c.*, u.display_name AS resident_name FROM cases c JOIN users u ON u.id = c.resident_id '
               'WHERE c.id=?')
        params = [case_id]
        if user.role != 'staff':
            sql += ' AND c.resident_id=?'
            params.append(user.id)
        row = self.db.execute(sql, params).fetchone()
        if row is None:
            raise NotFound('Request not found.')
        return dict(row)

    def _overdue(self, case):
        return case['status'] == 'Needs review' and datetime.fromisoformat(case['due_at']) < self.clock()

    @staticmethod
    def _resident_view(case):
        keys = ('id', 'location', 'description', 'entry_permission', 'status', 'verified_summary', 'priority', 'created_at')
        return {key: case[key] for key in keys}

    def _staff_view(self, case):
        view = dict(case)
        view['candidate'] = json.loads(case['draft']) if case['draft'] else None
        view['overdue'] = self._overdue(case)
        view['safety_flag'] = bool(case['safety_flag'])
        del view['draft']
        return view

    # ----- resident operations -----------------------------------------------------------------

    def submit_request(self, token, description, location, entry_permission):
        user = self._require(token, 'resident')
        description, location = (description or '').strip(), (location or '').strip()
        if not description or not location:
            raise ValueError('Describe the problem and its location.')
        if len(description) > 2000 or len(location) > 120:
            raise ValueError('Description or location is too long.')
        if entry_permission not in ENTRY_CHOICES:
            raise ValueError('Choose an explicit entry preference.')
        now = self.clock()
        with self.db:
            cursor = self.db.execute(
                'INSERT INTO cases(resident_id, description, location, entry_permission, status, safety_flag, created_at, due_at) '
                'VALUES(?,?,?,?,?,?,?,?)',
                (user.id, description, location, entry_permission, 'Needs review', int(safety_warning(description)),
                 self._iso(now), self._iso(now + REVIEW_TARGET)))
            self._event(cursor.lastrowid, user, 'Submitted', entry_permission, resident_visible=True)
        return cursor.lastrowid

    def my_requests(self, token):
        user = self._require(token, 'resident')
        rows = self.db.execute('SELECT * FROM cases WHERE resident_id=? ORDER BY id DESC', (user.id,))
        return [self._resident_view(dict(row)) for row in rows]

    # ----- reads for either role ---------------------------------------------------------------

    def get_request(self, token, case_id):
        user = self._authenticate(token)
        case = self._case_for(user, case_id)
        return self._staff_view(case) if user.role == 'staff' else self._resident_view(case)

    def timeline(self, token, case_id):
        """Staff see every event with detail. Residents see only their own case's milestones."""
        user = self._authenticate(token)
        case = self._case_for(user, case_id)
        if user.role == 'staff':
            rows = self.db.execute('SELECT actor_label, action, time, detail FROM events WHERE case_id=? ORDER BY id',
                                   (case['id'],))
            return [dict(row) for row in rows]
        rows = self.db.execute('SELECT action, time FROM events WHERE case_id=? AND resident_visible=1 ORDER BY id',
                               (case['id'],))
        return [{'step': RESIDENT_LABELS.get(row['action'], row['action']), 'time': row['time']} for row in rows]

    # ----- staff operations --------------------------------------------------------------------

    def queue(self, token, statuses=None, priority=None, search='', overdue_only=False, safety_only=False):
        self._require(token, 'staff')
        now = self._iso()
        clauses, params = [], []
        if statuses:
            if any(status not in STATUSES for status in statuses):
                raise ValueError('Unknown status filter.')
            clauses.append(f"c.status IN ({','.join('?' * len(statuses))})")
            params.extend(statuses)
        if priority == 'Not set':
            clauses.append('c.priority IS NULL')
        elif priority:
            if priority not in PRIORITIES:
                raise ValueError('Unknown priority filter.')
            clauses.append('c.priority=?')
            params.append(priority)
        search = (search or '').strip()[:100]
        if search:
            pattern = '%' + search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            text = ' OR '.join(f"{column} LIKE ? ESCAPE '\\'" for column in
                               ('c.description', 'c.location', 'u.display_name', 'u.username', 'c.assigned_to'))
            params.extend([pattern] * 5)
            number = search.lstrip('#')
            if number.isdigit():
                text += ' OR c.id=?'
                params.append(int(number))
            clauses.append(f'({text})')
        if overdue_only:
            clauses.append("c.status='Needs review' AND c.due_at < ?")
            params.append(now)
        if safety_only:
            clauses.append('c.safety_flag=1')
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        rows = self.db.execute(
            'SELECT c.*, u.display_name AS resident_name FROM cases c JOIN users u ON u.id = c.resident_id '
            f"{where} ORDER BY CASE WHEN c.status='Needs review' AND c.due_at < ? THEN 0 ELSE 1 END, "
            "CASE c.priority WHEN 'Emergency review' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END, c.id DESC",
            params + [now])
        return [{'id': row['id'], 'status': row['status'], 'priority': row['priority'] or 'Not set',
                 'location': row['location'], 'resident': row['resident_name'], 'assigned_to': row['assigned_to'] or '',
                 'ai_state': row['ai_state'], 'overdue': self._overdue(row), 'safety_flag': bool(row['safety_flag']),
                 'submitted': row['created_at']} for row in rows]

    def queue_counts(self, token):
        self._require(token, 'staff')
        counts = {status: 0 for status in STATUSES}
        for row in self.db.execute('SELECT status, COUNT(*) AS n FROM cases GROUP BY status'):
            counts[row['status']] = row['n']
        counts['Overdue'] = self.db.execute("SELECT COUNT(*) FROM cases WHERE status='Needs review' AND due_at < ?",
                                            (self._iso(),)).fetchone()[0]
        counts['Open safety flags'] = self.db.execute(
            "SELECT COUNT(*) FROM cases WHERE safety_flag=1 AND status != 'Completed'").fetchone()[0]
        return counts

    def request_draft(self, token, case_id, expected_version, client):
        """Generate, validate, and save a candidate; any failure is recorded and manual review continues."""
        user = self._require(token, 'staff')
        case = self._case_for(user, case_id)
        if case['version'] != expected_version or case['status'] != 'Needs review':
            raise ValueError('Request changed. Reload it before drafting.')
        try:
            if client is None:
                raise RuntimeError('Draft service unavailable')
            candidate = generate_draft(case['description'], client)
        except Exception as error:
            self._require(token, 'staff')
            self._save_draft(user, case, expected_version, failure_reason='Generation failed: ' + type(error).__name__)
            return False
        # Generation can take seconds: confirm the session still exists (no logout or expiry) before writing.
        self._require(token, 'staff')
        try:
            validate_candidate(candidate, case['description'])
        except ValueError as error:
            self._save_draft(user, case, expected_version, failure_reason='Candidate validation failed: ' + str(error))
            return False
        self._save_draft(user, case, expected_version, candidate)
        return True

    def _save_draft(self, user, case, expected_version, draft=None, failure_reason=''):
        if draft is not None:
            validate_candidate(draft, case['description'])
            stored, state = json.dumps(draft), 'Draft ready'
        else:
            stored = case['draft']
            state = 'Retry failed; prior draft retained' if case['draft'] else 'Manual review needed'
        with self.db:
            cursor = self.db.execute(
                "UPDATE cases SET draft=?, ai_state=?, version=version+1 WHERE id=? AND version=? AND status='Needs review'",
                (stored, state, case['id'], expected_version))
            if cursor.rowcount != 1:
                raise ValueError('Request changed. Reload it before saving a draft.')
            self._event(case['id'], user, 'AI candidate saved' if draft else 'AI drafting failed', failure_reason,
                        label=f'Draft service (requested by {user.display_name})')

    def approve(self, token, case_id, expected_version, summary, priority, assigned_to):
        user = self._require(token, 'staff')
        summary, assigned_to = (summary or '').strip(), (assigned_to or '').strip()
        if not summary or not assigned_to or len(summary) > 2000 or len(assigned_to) > 120:
            raise ValueError('Staff must enter a verified summary and assignee.')
        if priority not in PRIORITIES:
            raise ValueError('Choose a staff-confirmed priority.')
        case = self._case_for(user, case_id)
        candidate = json.loads(case['draft']) if case['draft'] else None
        detail = {'priority': priority, 'assigned_to': assigned_to,
                  'summary_edited': summary != candidate['summary'].strip() if candidate else None}
        with self.db:
            cursor = self.db.execute(
                "UPDATE cases SET verified_summary=?, priority=?, assigned_to=?, status='Assigned', version=version+1 "
                "WHERE id=? AND version=? AND status='Needs review'",
                (summary, priority, assigned_to, case['id'], expected_version))
            if cursor.rowcount != 1:
                raise ValueError('Request changed or was already approved. Reload it.')
            self._event(case['id'], user, 'Approved and assigned', json.dumps(detail), resident_visible=True)
        return expected_version + 1

    def advance(self, token, case_id, expected_version, next_status):
        user = self._require(token, 'staff')
        previous = {target: source for source, target in NEXT_STATUS.items()}.get(next_status)
        if previous is None:
            raise ValueError('Invalid workflow transition.')
        case = self._case_for(user, case_id)
        with self.db:
            cursor = self.db.execute('UPDATE cases SET status=?, version=version+1 WHERE id=? AND version=? AND status=?',
                                     (next_status, case['id'], expected_version, previous))
            if cursor.rowcount != 1:
                raise ValueError('Request changed or the status transition is invalid.')
            self._event(case['id'], user, next_status, resident_visible=True)
        return expected_version + 1
