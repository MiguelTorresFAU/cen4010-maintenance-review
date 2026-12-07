"""Streamlit front end: `streamlit run app.py`.

The page holds only an opaque session token in server-side Streamlit session state. Every read and write
goes through service.MaintenanceService, which resolves the token to a user and enforces role and
ownership rules. Hiding or showing screens here is presentation, not access control.
"""
import os
from datetime import datetime
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from service import AccessDenied, AuthError, MaintenanceService, NotFound
from workflow import ANSWER_LIMIT, ENTRY_CHOICES, NEXT_STATUS, PRIORITIES, QUESTION_LIMIT, STATUSES

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
st.set_page_config(page_title='Maintenance Requests', page_icon='🔧', layout='wide')
service = MaintenanceService(os.environ.get('MAINTENANCE_DB', str(ROOT / 'maintenance.sqlite3')))

ENTRY_HELP = ['Staff contact you before any visit.', 'Maintenance may enter if you are not home.',
              'Maintenance may not enter unless you are present.']
SOURCE_LABELS = {'report': 'original report', 'location': 'location'}
STATUS_COLOR = {'Needs review': 'orange', 'Assigned': 'blue', 'In progress': 'violet', 'Completed': 'green'}
EMERGENCY = ('If there is immediate danger, leave the area and contact local emergency services and your property’s '
             'emergency maintenance line. This prototype does not dispatch help.')


def when(timestamp):
    return datetime.fromisoformat(timestamp).strftime('%b %d, %Y %H:%M UTC')


def notice(message, kind='success'):
    st.session_state['notice'] = (kind, message)


def show_notice():
    if 'notice' in st.session_state:
        kind, message = st.session_state.pop('notice')
        getattr(st, kind)(message)


def sign_out(message=None):
    service.logout(st.session_state.get('token'))
    for key in list(st.session_state):  # drop the token and every widget value from the previous user
        del st.session_state[key]
    if message:
        notice(message, 'info')


def act(action):
    """Run a service call and turn expected refusals into messages instead of tracebacks."""
    try:
        return action()
    except AuthError as error:
        sign_out(str(error))
        st.rerun()
    except (ValueError, NotFound, AccessDenied) as error:
        st.error(str(error))
    return None


def ai_client(simulate_failure):
    if simulate_failure or os.environ.get('MAINTENANCE_DISABLE_AI') == '1' or not os.environ.get('GEMINI_API_KEY'):
        return None
    try:
        from google import genai
        return genai.Client(api_key=os.environ['GEMINI_API_KEY'])
    except Exception:
        return None


# ----- signed out ---------------------------------------------------------------------------------

def auth_screen():
    st.title('🔧 Maintenance Requests')
    st.caption('Local classroom prototype. Use fictional names, units, and reports only.')
    show_notice()
    sign_in_tab, register_tab = st.tabs(['Sign in', 'Create resident account'])
    with sign_in_tab:
        with st.form('sign_in', clear_on_submit=True):
            username = st.text_input('Username', key='login_username')
            password = st.text_input('Password', type='password', key='login_password')
            submitted = st.form_submit_button('Sign in', type='primary', key='login_submit')
        if submitted:
            try:
                st.session_state['token'] = service.login(username, password)
                st.rerun()
            except AuthError as error:
                st.error(str(error))
    with register_tab:
        st.caption('This creates a resident account. Staff accounts are created locally by an administrator '
                   'with `python manage.py create-staff`.')
        with st.form('register', clear_on_submit=True):
            username = st.text_input('Choose a username', key='reg_username', help='3-32 lowercase letters, digits, . _ -')
            display_name = st.text_input('Display name', key='reg_name')
            password = st.text_input('Password (at least 10 characters)', type='password', key='reg_password')
            repeat = st.text_input('Repeat password', type='password', key='reg_repeat')
            submitted = st.form_submit_button('Create account', key='reg_submit')
        if submitted:
            if password != repeat:
                st.error('Passwords did not match.')
            else:
                try:
                    service.register_resident(username, display_name, password)
                    st.success('Account created. Sign in on the Sign in tab.')
                except ValueError as error:
                    st.error(str(error))
    if not service.staff_exists():
        st.info('No staff account exists yet. Run `python manage.py create-staff` in the project folder.')


# ----- resident -----------------------------------------------------------------------------------

def resident_screen(token, user):
    st.title(f"Hello, {user['display_name']}")
    show_notice()
    report_tab, requests_tab = st.tabs(['Report an issue', 'My requests'])
    with report_tab:
        st.info(EMERGENCY)
        with st.form('intake'):
            location = st.text_input('Where is the problem?', key='intake_location', max_chars=120,
                                     placeholder='Example: kitchen, under the sink')
            description = st.text_area('What is happening?', key='intake_description', max_chars=2000,
                                       placeholder='What you see or hear, when it started, and anything you tried.')
            entry = st.radio('If you are not home, may maintenance enter?', ENTRY_CHOICES, index=None,
                             captions=ENTRY_HELP, key='intake_entry')
            submitted = st.form_submit_button('Submit request', type='primary', key='intake_submit')
        if submitted:
            case_id = act(lambda: service.submit_request(token, description, location, entry))
            if case_id:
                notice(f'Request #{case_id} submitted. Staff will review it; you can follow it under My requests.')
                st.rerun()
    with requests_tab:
        requests = act(lambda: service.my_requests(token)) or []
        if not requests:
            st.info('You have no requests yet.')
            return
        choice = st.selectbox('Request', [r['id'] for r in requests], key='resident_selected',
                              format_func=lambda i: next(f"#{r['id']} · {r['location']} · {r['status']}"
                                                         for r in requests if r['id'] == i))
        case = act(lambda: service.get_request(token, choice))
        if case:
            resident_case(token, case)


def resident_case(token, case):
    step = STATUSES.index(case['status'])
    with st.container(border=True):
        st.markdown(f"**Request #{case['id']}** :{STATUS_COLOR[case['status']]}-badge[{case['status']}]")
        st.progress((step + 1) / len(STATUSES), text=f"Step {step + 1} of {len(STATUSES)}: {case['status']}")
        left, right = st.columns(2)
        with left:
            st.caption('What you reported')
            st.text(case['description'])
            st.caption(f"Location: {case['location']}  ·  Entry: {case['entry_permission']}")
        with right:
            st.caption('Staff-confirmed details')
            if case['verified_summary']:
                st.text(case['verified_summary'])
                st.caption(f"Priority: {case['priority']}")
            else:
                st.write('Waiting for staff review.')
            if case['status'] != 'Completed':
                st.caption('No appointment has been scheduled through this app.')
    resident_questions(token, case)
    st.markdown('**Progress**')
    for item in act(lambda: service.timeline(token, case['id'])) or []:
        st.markdown(f"- {item['step']} — {when(item['time'])}")


def resident_questions(token, case):
    questions = act(lambda: service.clarifications(token, case['id'])) or []
    if not questions:
        return
    st.markdown('**Questions from staff**')
    for item in questions:
        with st.container(border=True):
            st.caption(f"Staff asked · {when(item['asked_at'])}")
            st.text(item['question'])
            if item['state'] == 'Answered':
                st.caption(f"Your answer · {when(item['closed_at'])}")
                st.text(item['answer'])
            elif item['state'] == 'Withdrawn':
                st.caption('Staff withdrew this question; no answer is needed.')
            else:
                st.warning('Staff are waiting for your answer before they can approve this request.')
                with st.form(f"answer-{item['id']}"):
                    answer = st.text_area('Your answer', key=f"answer_text_{item['id']}", max_chars=ANSWER_LIMIT)
                    submitted = st.form_submit_button('Send answer', type='primary', key=f"answer_submit_{item['id']}")
                if submitted and act(lambda: service.answer_question(token, case['id'], item['id'], answer)):
                    notice('Answer sent. Staff will see it with your request.')
                    st.rerun()


# ----- staff --------------------------------------------------------------------------------------

def staff_screen(token, user):
    st.title('Staff workbench')
    show_notice()
    counts = act(lambda: service.queue_counts(token))
    if not counts:
        return
    for column, label in zip(st.columns(7), ('Needs review', 'Overdue', 'Awaiting resident', 'Assigned',
                                             'In progress', 'Completed', 'Open safety flags')):
        column.metric(label, counts[label])
    with st.container(border=True):
        a, b, c, d = st.columns([3, 1.4, 3, 1.6])
        statuses = a.multiselect('Status', STATUSES, default=['Needs review', 'Assigned', 'In progress'], key='f_status')
        priority = b.selectbox('Priority', ['Any', 'Not set', *PRIORITIES], key='f_priority')
        search = c.text_input('Search', key='f_search', placeholder='#id, location, resident, assignee, or text')
        overdue = d.checkbox('Overdue only', key='f_overdue')
        safety = d.checkbox('Safety flags only', key='f_safety')
        awaiting = d.checkbox('Awaiting resident only', key='f_awaiting')
    rows = act(lambda: service.queue(token, statuses or None, None if priority == 'Any' else priority,
                                     search, overdue, safety, awaiting)) or []
    st.caption(f'{len(rows)} request(s) match. Overdue requests are listed first.')
    if not rows:
        st.info('No requests match these filters.')
        return
    st.dataframe([{'#': r['id'], 'Status': r['status'], 'Priority': r['priority'], 'Location': r['location'],
                   'Resident': r['resident'], 'Assigned to': r['assigned_to'],
                   'Flags': ' '.join(f for f, on in (('Overdue', r['overdue']), ('Safety', r['safety_flag']),
                                                       ('Awaiting resident', r['awaiting_resident'])) if on),
                   'Submitted': when(r['submitted'])} for r in rows], hide_index=True, width='stretch')
    labels = {r['id']: f"#{r['id']} · {r['location']} · {r['status']}" for r in rows}
    selected = st.selectbox('Open request', list(labels), format_func=labels.get, key='staff_selected')
    case = act(lambda: service.get_request(token, selected))
    if case:
        staff_case(token, case)


def staff_case(token, case):
    st.divider()
    st.subheader(f"Request #{case['id']}")
    st.markdown(f":{STATUS_COLOR[case['status']]}-badge[{case['status']}]  "
                f"Resident: **{case['resident_name']}**  ·  Review target {when(case['due_at'])}")
    if case['overdue']:
        st.warning('This request has passed its 24-hour demo review target.')
    if case['safety_flag']:
        st.warning('Possible safety concern in the report or a resident answer. Verify urgency and follow '
                   'property policy.')
    questions = act(lambda: service.clarifications(token, case['id'])) or []
    source, draft = st.columns(2)
    with source.container(border=True):
        st.markdown('**Resident source text** · immutable')
        st.caption('Original report')
        st.text(case['description'])
        st.caption('Location')
        st.text(case['location'])
        st.caption(f"Entry preference chosen by resident: {case['entry_permission']} (staff confirm)")
        for item in questions:
            if item['state'] == 'Answered':
                st.caption(f"Resident answer to Q#{item['id']}")
                st.text(item['answer'])
    with draft.container(border=True):
        st.markdown(f"**AI candidate** · {case['ai_state']}")
        candidate = case['candidate']
        if candidate:
            st.text(candidate['summary'])
            st.caption('Exact quotes, matched by the service against the resident source text')
            for item in case['evidence']:
                where = ', '.join(SOURCE_LABELS.get(key, key.replace('answer:', 'answer to Q#'))
                                  for key in item['sources'])
                st.text(f"“{item['quote']}” — {where}")
            if candidate['questions']:
                st.caption('Suggested clarification questions')
                for question in candidate['questions']:
                    st.text(f'• {question}')
            st.caption('Quotes are checked mechanically. Verify the summary against the original report.')
        else:
            st.caption('No candidate. Staff can review manually.')
        if case['status'] == 'Needs review':
            simulate = st.checkbox('Demonstrate AI service failure', key=f"simulate_failure_{case['id']}_{case['version']}")
            if st.button('Prepare AI candidate', key=f"draft_button_{case['id']}_{case['version']}"):
                ok = act(lambda: service.request_draft(token, case['id'], case['version'], ai_client(simulate)))
                if ok is not None:
                    notice('Candidate ready for review.' if ok else
                           'Drafting failed and was recorded. Any earlier candidate was kept. Continue manually.',
                           'success' if ok else 'warning')
                    st.rerun()
    staff_questions(token, case, questions)
    if case['status'] == 'Needs review' and case['awaiting_resident']:
        st.info('Approval is blocked until the resident answers the open question or staff withdraws it.')
    elif case['status'] == 'Needs review':
        with st.form(f"review-{case['id']}-{case['version']}"):
            st.markdown('**Staff approval**')
            summary = st.text_area('Verified work-order summary', key=f"approve_summary_{case['id']}_{case['version']}",
                                   value=candidate['summary'] if candidate else case['description'])
            priority = st.selectbox('Priority', PRIORITIES, index=None, placeholder='Choose after review',
                                    key=f"approve_priority_{case['id']}_{case['version']}")
            assignee = st.text_input('Assign to', key=f"approve_assignee_{case['id']}_{case['version']}", placeholder='Technician or team')
            verified = st.checkbox('I checked the original report and verified the summary, priority, entry '
                                   'preference, and assignment.', key=f"approve_verified_{case['id']}_{case['version']}")
            submitted = st.form_submit_button('Approve and assign', type='primary', key=f"approve_submit_{case['id']}_{case['version']}")
        if submitted:
            if not verified:
                st.error('Complete the staff verification before approving.')
            elif act(lambda: service.approve(token, case['id'], case['version'], summary, priority, assignee)):
                notice(f"Request #{case['id']} approved and assigned.")
                st.rerun()
    elif case['status'] in NEXT_STATUS:
        st.markdown(f"**Verified summary** · {case['priority']} · assigned to {case['assigned_to']}")
        st.text(case['verified_summary'])
        target = NEXT_STATUS[case['status']]
        if st.button(f'Mark {target.lower()}', type='primary', key=f"advance_button_{case['id']}_{case['version']}"):
            if act(lambda: service.advance(token, case['id'], case['version'], target)):
                notice(f"Request #{case['id']} marked {target.lower()}.")
                st.rerun()
    else:
        st.markdown(f"**Completed** · {case['priority']} · assigned to {case['assigned_to']}")
        st.text(case['verified_summary'])
    with st.expander('Event history', expanded=False):
        st.dataframe([{'Time': when(e['time']), 'Actor': e['actor_label'], 'Action': e['action'], 'Detail': e['detail']}
                      for e in act(lambda: service.timeline(token, case['id'])) or []],
                     hide_index=True, width='stretch')


def staff_questions(token, case, questions):
    scope = f"{case['id']}_{case['version']}"
    with st.container(border=True):
        st.markdown('**Clarification with resident**')
        for item in questions:
            st.caption(f"Q#{item['id']} · {item['state']} · asked by {item['asked_by']} · {when(item['asked_at'])}")
            st.text(item['question'])
            if item['state'] == 'Answered':
                st.caption(f"Answered by {item['closed_by']} · {when(item['closed_at'])}")
                st.text(item['answer'])
            elif item['state'] == 'Withdrawn':
                st.caption(f"Withdrawn by {item['closed_by']}")
        if case['status'] != 'Needs review':
            if not questions:
                st.caption('No clarification was requested.')
            return
        open_item = next((item for item in questions if item['state'] == 'Open'), None)
        if open_item:
            st.caption('Waiting for the resident. Withdraw only if review must continue without an answer.')
            if st.button('Withdraw question', key=f'withdraw_button_{scope}'):
                if act(lambda: service.withdraw_question(token, case['id'], case['version'], open_item['id'])):
                    notice(f"Question #{open_item['id']} withdrawn.", 'info')
                    st.rerun()
            return
        with st.form(f'ask-{scope}'):
            question = st.text_input('Ask the resident one question', key=f'ask_text_{scope}', max_chars=QUESTION_LIMIT,
                                     placeholder='Example: Is water still dripping when the tap is off?')
            submitted = st.form_submit_button('Send question', key=f'ask_submit_{scope}')
        if submitted and act(lambda: service.ask_question(token, case['id'], case['version'], question)):
            notice('Question sent. Approval is blocked until the resident answers or you withdraw it.', 'info')
            st.rerun()


# ----- entry point --------------------------------------------------------------------------------

token = st.session_state.get('token')
user = None
if token:
    try:
        user = service.whoami(token)
    except AuthError as error:
        sign_out(str(error))
if user is None:
    auth_screen()
else:
    with st.sidebar:
        st.markdown(f"Signed in as **{user['display_name']}**")
        st.caption(f"{user['username']} · {user['role']}")
        if st.button('Sign out', key='logout'):
            sign_out('Signed out.')
            st.rerun()
        st.divider()
        st.caption('Local classroom prototype. Fictional data only. Not a production system.')
    if user['role'] == 'staff':
        staff_screen(token, user)
    else:
        resident_screen(token, user)
