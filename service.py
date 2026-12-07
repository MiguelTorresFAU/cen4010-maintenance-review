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
from workflow import (ANSWER_LIMIT, ENTRY_CHOICES, MAX_QUESTIONS, NEXT_STATUS, PRIORITIES, QUESTION_LIMIT, STATUSES,
                      generate_draft, quote_sources, safety_warning, validate_candidate)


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
    'Clarification requested': 'Staff asked you a question',
    'Clarification answered': 'You answered a staff question',
    'Clarification withdrawn': 'Staff withdrew a question',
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

-- Clarification round trip (added in the final pass; CREATE IF NOT EXISTS makes it an additive migration for
-- databases created by the earlier version). A question is open until exactly one closure row exists for it.
CREATE TABLE IF NOT EXISTS clarification_questions (
    id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES cases(id),
    asked_by INTEGER NOT NULL REFERENCES users(id), question TEXT NOT NULL, asked_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clarification_closures (
    question_id INTEGER PRIMARY KEY REFERENCES clarification_questions(id),
    kind TEXT NOT NULL CHECK (kind IN ('answered', 'withdrawn')), answer TEXT,
    closed_by INTEGER NOT NULL REFERENCES users(id), closed_at TEXT NOT NULL,
    CHECK ((kind = 'answered') = (answer IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS questions_by_case ON clarification_questions(case_id);
CREATE TRIGGER IF NOT EXISTS questions_no_update BEFORE UPDATE ON clarification_questions
    BEGIN SELECT RAISE(ABORT, 'clarification questions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS questions_no_delete BEFORE DELETE ON clarification_questions
    BEGIN SELECT RAISE(ABORT, 'clarification questions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS closures_no_update BEFORE UPDATE ON clarification_closures
    BEGIN SELECT RAISE(ABORT, 'clarification answers are immutable'); END;
CREATE TRIGGER IF NOT EXISTS closures_no_delete BEFORE DELETE ON clarification_closures
    BEGIN SELECT RAISE(ABORT, 'clarification answers are immutable'); END;
CREATE TRIGGER IF NOT EXISTS answers_only_by_owner BEFORE INSERT ON clarification_closures
    WHEN NEW.kind = 'answered' AND NEW.closed_by IS NOT (
        SELECT c.resident_id FROM clarification_questions q JOIN cases c ON c.id = q.case_id WHERE q.id = NEW.question_id)
    BEGIN SELECT RAISE(ABORT, 'only the owning resident may answer'); END;
'''

# SQL fragment: does case {case} have a question with no closure?
OPEN_QUESTION = ('EXISTS (SELECT 1 FROM clarification_questions q WHERE q.case_id = {case} '
                 'AND NOT EXISTS (SELECT 1 FROM clarification_closures r WHERE r.question_id = q.id))')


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

    def _open_question(self, case_id):
        row = self.db.execute(
            'SELECT q.id FROM clarification_questions q LEFT JOIN clarification_closures r ON r.question_id = q.id '
            'WHERE q.case_id=? AND r.question_id IS NULL', (case_id,)).fetchone()
        return row['id'] if row else None

    def _answered(self, case_id):
        rows = self.db.execute(
            "SELECT q.id, q.question, r.answer FROM clarification_questions q JOIN clarification_closures r "
            "ON r.question_id = q.id WHERE q.case_id=? AND r.kind='answered' ORDER BY q.id", (case_id,))
        return [dict(row) for row in rows]

    def _sources(self, case_id, case):
        """Immutable resident-written texts that AI quotes may come from, keyed for provenance display."""
        sources = {'report': case['description'], 'location': case['location']}
        sources.update({f"answer:{row['id']}": row['answer'] for row in self._answered(case_id)})
        return sources

    def _overdue(self, case):
        return case['status'] == 'Needs review' and datetime.fromisoformat(case['due_at']) < self.clock()

    @staticmethod
    def _resident_view(case):
        keys = ('id', 'location', 'description', 'entry_permission', 'status', 'verified_summary', 'priority', 'created_at')
        return {key: case[key] for key in keys}

    def _staff_view(self, case):
        view = dict(case)
        view['candidate'] = json.loads(case['draft']) if case['draft'] else None
        view['evidence'] = (quote_sources(view['candidate']['evidence'], self._sources(case['id'], case))
                            if view['candidate'] else [])
        view['awaiting_resident'] = self._open_question(case['id']) is not None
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

    def queue(self, token, statuses=None, priority=None, search='', overdue_only=False, safety_only=False,
              awaiting_only=False):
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
        if awaiting_only:
            clauses.append(OPEN_QUESTION.format(case='c.id'))
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        rows = self.db.execute(
            f"SELECT c.*, u.display_name AS resident_name, {OPEN_QUESTION.format(case='c.id')} AS awaiting "
            f"FROM cases c JOIN users u ON u.id = c.resident_id {where} ORDER BY CASE WHEN c.status='Needs review' AND c.due_at < ? THEN 0 ELSE 1 END, "
            "CASE c.priority WHEN 'Emergency review' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END, c.id DESC",
            params + [now])
        return [{'id': row['id'], 'status': row['status'], 'priority': row['priority'] or 'Not set',
                 'location': row['location'], 'resident': row['resident_name'], 'assigned_to': row['assigned_to'] or '',
                 'ai_state': row['ai_state'], 'overdue': self._overdue(row), 'safety_flag': bool(row['safety_flag']),
                 'awaiting_resident': bool(row['awaiting']), 'submitted': row['created_at']} for row in rows]

    def queue_counts(self, token):
        self._require(token, 'staff')
        counts = {status: 0 for status in STATUSES}
        for row in self.db.execute('SELECT status, COUNT(*) AS n FROM cases GROUP BY status'):
            counts[row['status']] = row['n']
        counts['Overdue'] = self.db.execute("SELECT COUNT(*) FROM cases WHERE status='Needs review' AND due_at < ?",
                                            (self._iso(),)).fetchone()[0]
        counts['Open safety flags'] = self.db.execute(
            "SELECT COUNT(*) FROM cases WHERE safety_flag=1 AND status != 'Completed'").fetchone()[0]
        counts['Awaiting resident'] = self.db.execute(
            f"SELECT COUNT(*) FROM cases WHERE {OPEN_QUESTION.format(case='cases.id')}").fetchone()[0]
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
            context = {'location': case['location'], 'entry_preference': case['entry_permission'],
                       'clarifications': [{'question': row['question'], 'resident_answer': row['answer']}
                                          for row in self._answered(case['id'])]}
            candidate = generate_draft(case['description'], client, context)
        except Exception as error:
            self._require(token, 'staff')
            self._save_draft(user, case, expected_version, failure_reason='Generation failed: ' + type(error).__name__)
            return False
        # Generation can take seconds: confirm the session still exists (no logout or expiry) before writing.
        self._require(token, 'staff')
        try:
            validate_candidate(candidate, self._sources(case['id'], case))
        except ValueError as error:
            self._save_draft(user, case, expected_version, failure_reason='Candidate validation failed: ' + str(error))
            return False
        self._save_draft(user, case, expected_version, candidate)
        return True

    def _save_draft(self, user, case, expected_version, draft=None, failure_reason=''):
        if draft is not None:
            validate_candidate(draft, self._sources(case['id'], case))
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
                f"WHERE id=? AND version=? AND status='Needs review' AND NOT {OPEN_QUESTION.format(case='cases.id')}",
                (summary, priority, assigned_to, case['id'], expected_version))
            if cursor.rowcount != 1:
                if self._open_question(case['id']) is not None:
                    raise ValueError('Approval is blocked until the resident answers the open question '
                                     'or staff withdraws it.')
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

    # ----- clarification round trip ------------------------------------------------------------

    def clarifications(self, token, case_id):
        """Questions and answers for one request. Readable by staff and by the owning resident only."""
        user = self._authenticate(token)
        case = self._case_for(user, case_id)
        rows = self.db.execute(
            'SELECT q.id, q.question, q.asked_at, a.display_name AS asked_by, r.kind, r.answer, r.closed_at, '
            'c.display_name AS closed_by FROM clarification_questions q JOIN users a ON a.id = q.asked_by '
            'LEFT JOIN clarification_closures r ON r.question_id = q.id LEFT JOIN users c ON c.id = r.closed_by '
            'WHERE q.case_id=? ORDER BY q.id', (case['id'],))
        items = []
        for row in rows:
            state = {'answered': 'Answered', 'withdrawn': 'Withdrawn'}.get(row['kind'], 'Open')
            item = {'id': row['id'], 'question': row['question'], 'asked_at': row['asked_at'], 'state': state,
                    'answer': row['answer'], 'closed_at': row['closed_at']}
            if user.role == 'staff':
                item.update(asked_by=row['asked_by'], closed_by=row['closed_by'])
            items.append(item)
        return items

    def ask_question(self, token, case_id, expected_version, question):
        """Staff ask the owning resident one bounded question while the request still needs review."""
        user = self._require(token, 'staff')
        question = (question or '').strip()
        if not 5 <= len(question) <= QUESTION_LIMIT:
            raise ValueError(f'Write a question of 5 to {QUESTION_LIMIT} characters.')
        case = self._case_for(user, case_id)
        with self.db:
            cursor = self.db.execute(
                "UPDATE cases SET version=version+1 WHERE id=? AND version=? AND status='Needs review' "
                f"AND NOT {OPEN_QUESTION.format(case='cases.id')} "
                'AND (SELECT COUNT(*) FROM clarification_questions WHERE case_id = cases.id) < ?',
                (case['id'], expected_version, MAX_QUESTIONS))
            if cursor.rowcount != 1:
                if self._open_question(case['id']) is not None:
                    raise ValueError('This request already has an open question.')
                count = self.db.execute('SELECT COUNT(*) FROM clarification_questions WHERE case_id=?',
                                        (case['id'],)).fetchone()[0]
                if count >= MAX_QUESTIONS:
                    raise ValueError(f'A request can have at most {MAX_QUESTIONS} clarification questions.')
                raise ValueError('Request changed or is no longer waiting for review. Reload it.')
            question_id = self.db.execute(
                'INSERT INTO clarification_questions(case_id, asked_by, question, asked_at) VALUES(?,?,?,?)',
                (case['id'], user.id, question, self._iso())).lastrowid
            self._event(case['id'], user, 'Clarification requested', f'Question #{question_id}', resident_visible=True)
        return expected_version + 1

    def answer_question(self, token, case_id, question_id, answer):
        """Only the owning resident answers, once. The answer bumps the version and clears any AI candidate."""
        user = self._require(token, 'resident')
        answer = (answer or '').strip()
        if not 1 <= len(answer) <= ANSWER_LIMIT:
            raise ValueError(f'Write an answer of 1 to {ANSWER_LIMIT} characters.')
        case = self._case_for(user, case_id)  # foreign and missing requests raise the same NotFound
        question = self._question_for(case['id'], question_id)
        try:
            with self.db:
                self.db.execute("INSERT INTO clarification_closures(question_id, kind, answer, closed_by, closed_at) "
                                "VALUES(?, 'answered', ?, ?, ?)", (question['id'], answer, user.id, self._iso()))
                # An earlier candidate never saw this answer, so it is cleared; staff can draft again or review manually.
                # The safety prompt can only be raised by an answer, never cleared, and priority stays a staff decision.
                cursor = self.db.execute(
                    "UPDATE cases SET draft=NULL, version=version+1, safety_flag=MAX(safety_flag, ?), "
                    "ai_state=CASE WHEN draft IS NULL THEN ai_state ELSE 'Cleared after resident answer' END "
                    "WHERE id=? AND status='Needs review'", (int(safety_warning(answer)), case['id']))
                if cursor.rowcount != 1:
                    raise ValueError('This request is no longer waiting for an answer.')
                self._event(case['id'], user, 'Clarification answered', f"Question #{question['id']}",
                            resident_visible=True)
        except sqlite3.IntegrityError:
            raise ValueError('This question was already answered or withdrawn. Reload the request.') from None
        return True

    def withdraw_question(self, token, case_id, expected_version, question_id):
        """Staff close an unanswered question (for example, the resident is unreachable) so review can continue."""
        user = self._require(token, 'staff')
        case = self._case_for(user, case_id)
        question = self._question_for(case['id'], question_id)
        try:
            with self.db:
                cursor = self.db.execute("UPDATE cases SET version=version+1 WHERE id=? AND version=? "
                                         "AND status='Needs review'", (case['id'], expected_version))
                if cursor.rowcount != 1:
                    raise ValueError('Request changed. Reload it.')
                self.db.execute("INSERT INTO clarification_closures(question_id, kind, closed_by, closed_at) "
                                "VALUES(?, 'withdrawn', ?, ?)", (question['id'], user.id, self._iso()))
                self._event(case['id'], user, 'Clarification withdrawn', f"Question #{question['id']}",
                            resident_visible=True)
        except sqlite3.IntegrityError:
            raise ValueError('This question was already answered or withdrawn. Reload the request.') from None
        return expected_version + 1

    def _question_for(self, case_id, question_id):
        try:
            question_id = int(question_id)
        except (TypeError, ValueError):
            raise NotFound('Question not found.') from None
        row = self.db.execute('SELECT id FROM clarification_questions WHERE id=? AND case_id=?',
                              (question_id, case_id)).fetchone()
        if row is None:
            raise NotFound('Question not found.')
        return dict(row)
