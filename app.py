"""Run with streamlit run app.py. All roles and records are local demo data."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from workflow import Workflow, generate_draft, safety_warning

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
st.set_page_config(page_title='Maintenance Request Review', page_icon='🔧')
st.title('Maintenance Request Review')
st.caption('Classroom prototype · Use fictional requests · Roles below simulate staff and resident views')
store = Workflow(ROOT / 'demo.sqlite3')
view = st.sidebar.radio('View', ['Resident intake', 'Staff workbench', 'Resident status'])

if view == 'Resident intake':
    st.subheader('Report a maintenance issue')
    st.info('If there is immediate danger, move to safety and contact local emergency services and your property’s emergency maintenance contact. This prototype does not dispatch help.')
    with st.form('intake'):
        location = st.text_input('Location', placeholder='Fictional kitchen')
        description = st.text_area('What happened?', placeholder='Water is dripping beneath the kitchen sink. It started this morning.')
        entry = st.selectbox('Entry preference', ['Contact resident first', 'Permission granted', 'No entry permission'])
        submitted = st.form_submit_button('Submit request')
    if submitted:
        try:
            case_id = store.create(description, location, entry)
            st.success(f'Request {case_id} submitted for staff review.')
            if safety_warning(description):
                st.warning('The description includes a possible safety concern. Contact your property’s emergency maintenance contact promptly. Staff must confirm urgency.')
        except ValueError as error:
            st.error(str(error))
else:
    cases = store.queue()
    if not cases:
        st.info('Submit a fictional request to start the demonstration.')
        st.stop()
    selected = st.selectbox('Request', [case['id'] for case in cases])
    case = store.get(selected)
    st.subheader(f"Request {selected} · {case['status']}")
    st.write('Location', case['location'])
    st.write('Original resident description', case['description'])
    st.write('Entry preference', case['entry_permission'])
    if view == 'Resident status':
        st.write('Appointment', 'Not yet scheduled')
        if case['verified_summary']:
            st.write('Staff-confirmed summary', case['verified_summary'])
        st.stop()
    due = datetime.fromisoformat(case['due_at'])
    st.caption('Demo review target: ' + due.strftime('%Y-%m-%d %H:%M UTC'))
    if case['status'] == 'Needs review' and datetime.now(timezone.utc) > due:
        st.warning('This request has passed the demo review target.')
    if safety_warning(case['description']):
        st.warning('Possible safety concern. Staff must verify urgency and follow property policy.')
    st.write('AI drafting status', case['ai_state'])
    if case['status'] == 'Needs review':
        simulate_failure = st.checkbox('Demonstrate AI service failure')
        if st.button('Prepare AI candidate'):
            try:
                if simulate_failure or not os.getenv('GEMINI_API_KEY'):
                    raise RuntimeError('Draft service unavailable')
                from google import genai
                draft = generate_draft(case['description'], genai.Client(api_key=os.environ['GEMINI_API_KEY']))
                store.save_draft(selected, case['version'], draft)
                st.rerun()
            except Exception as error:
                if isinstance(error, ValueError) and 'Request changed' in str(error):
                    st.error(str(error))
                else:
                    try:
                        store.save_draft(selected, case['version'])
                        st.warning('AI drafting was unavailable or invalid. Staff can continue with manual review.')
                        case = store.get(selected)
                    except ValueError as conflict:
                        st.error(str(conflict))
        candidate = json.loads(case['draft']) if case['draft'] else None
        if candidate:
            st.write('Candidate summary for review', candidate['summary'])
            st.write('Exact resident source quotes', candidate['evidence'])
            st.write('Suggested clarification questions', candidate['questions'])
            st.caption('Source quotes are checked automatically. Staff must verify the summary against the original description.')
        with st.form(f"review-{selected}-{case['version']}"):
            summary = st.text_area('Staff-verified work-order summary', value=candidate['summary'] if candidate else case['description'])
            priority = st.selectbox('Staff-confirmed priority', ['Routine', 'Urgent', 'Emergency review'])
            assignee = st.text_input('Assign to', placeholder='Demo maintenance coordinator')
            verified = st.checkbox('I checked the original report and verified the summary, priority, entry preference, and assignment.')
            approve = st.form_submit_button('Approve and assign')
        if approve:
            try:
                if not verified:
                    raise ValueError('Complete the staff verification before approving.')
                store.approve(selected, case['version'], summary, priority, assignee)
                st.rerun()
            except ValueError as error:
                st.error(str(error))
    elif case['status'] in ('Assigned', 'In progress'):
        next_status = 'In progress' if case['status'] == 'Assigned' else 'Completed'
        if st.button('Mark ' + next_status.lower()):
            try:
                store.advance(selected, case['version'], next_status)
                st.rerun()
            except ValueError as error:
                st.error(str(error))
    st.dataframe(store.history(selected), hide_index=True)
