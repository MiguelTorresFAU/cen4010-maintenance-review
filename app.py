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
from workflow import ENTRY_CHOICES, NEXT_STATUS, PRIORITIES, STATUSES

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
st.set_page_config(page_title='Maintenance Requests', page_icon='🔧', layout='wide')
service = MaintenanceService(os.environ.get('MAINTENANCE_DB', str(ROOT / 'maintenance.sqlite3')))

ENTRY_HELP = ['Staff contact you before any visit.', 'Maintenance may enter if you are not home.',
              'Maintenance may not enter unless you are present.']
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
    st.markdown('**Progress**')
    for item in act(lambda: service.timeline(token, case['id'])) or []:
        st.markdown(f"- {item['step']} — {when(item['time'])}")


# ----- staff --------------------------------------------------------------------------------------

def staff_screen(token, user):
    st.title('Staff workbench')
    show_notice()
    counts = act(lambda: service.queue_counts(token))
    if not counts:
        return
    for column, label in zip(st.columns(6), ('Needs review', 'Overdue', 'Assigned', 'In progress', 'Completed',
                                             'Open safety flags')):
        column.metric(label, counts[label])
    with st.container(border=True):
        a, b, c, d = st.columns([3, 1.4, 3, 1.6])
        statuses = a.multiselect('Status', STATUSES, default=['Needs review', 'Assigned', 'In progress'], key='f_status')
        priority = b.selectbox('Priority', ['Any', 'Not set', *PRIORITIES], key='f_priority')
        search = c.text_input('Search', key='f_search', placeholder='#id, location, resident, assignee, or text')
        overdue = d.checkbox('Overdue only', key='f_overdue')
        safety = d.checkbox('Safety flags only', key='f_safety')
    rows = act(lambda: service.queue(token, statuses or None, None if priority == 'Any' else priority,
                                     search, overdue, safety)) or []
    st.caption(f'{len(rows)} request(s) match. Overdue requests are listed first.')
    if not rows:
        st.info('No requests match these filters.')
        return
    st.dataframe([{'#': r['id'], 'Status': r['status'], 'Priority': r['priority'], 'Location': r['location'],
                   'Resident': r['resident'], 'Assigned to': r['assigned_to'],
                   'Flags': ' '.join(f for f, on in (('Overdue', r['overdue']), ('Safety', r['safety_flag'])) if on),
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
        st.warning('Possible safety concern in the report. Verify urgency and follow property policy.')
    source, draft = st.columns(2)
    with source.container(border=True):
        st.markdown('**Original resident report**')
        st.text(case['description'])
        st.caption(f"Location: {case['location']}  ·  Entry: {case['entry_permission']}")
    with draft.container(border=True):
        st.markdown(f"**AI candidate** · {case['ai_state']}")
        candidate = case['candidate']
        if candidate:
            st.text(candidate['summary'])
            st.caption('Exact quotes from the report')
            for quote in candidate['evidence']:
                st.text(f'“{quote}”')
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
    if case['status'] == 'Needs review':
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
