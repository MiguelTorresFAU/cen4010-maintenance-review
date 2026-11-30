# Apartment Maintenance Request Review

A bounded prototype for the CEN4010 final project. Residents submit a fictional maintenance report. Gemini prepares a source-linked candidate work order. Staff review the original description, edit the summary, confirm priority and assignment, and track the work to completion. Resident status displays staff-confirmed information.

## Run locally

Python 3.10 or newer is required.

```sh
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Optionally set `GEMINI_API_KEY` in a local `.env`. This file and local SQLite case records are ignored by Git. Without a key, manual review remains available. Gemini receives the description when staff request AI drafting. Use fictional descriptions and locations. No notifications, appointments, or emergency dispatch are sent.

```sh
python -m unittest discover -s tests
```

## Demonstration

1. Select Resident intake. Submit “Water is dripping beneath the kitchen sink. It started this morning.” Use “Fictional kitchen” and Contact resident first.
2. Select Staff workbench. Prepare an AI candidate, then compare its summary and quotes against the original. Alternatively enable Demonstrate AI service failure and continue manually.
3. Edit the verified summary, confirm priority, enter a demo assignee, and check the verification box. Approve and assign.
4. Select Resident status to inspect the staff-confirmed status and summary. No appointment is invented.
5. Return to Staff workbench and mark In progress, then Completed. Inspect the event history.

## Architecture and instructor feedback

The implementation follows the course's Case and Workflow Intelligence architecture. [Architecture diagram](diagrams/architecture.mmd) names its intake, state store, orchestrator, queue, deadline monitor, human workbench, and audit elements. They are logical responsibilities inside one local application. [Sequence diagram](diagrams/sequence.mmd) shows the executed interactions, approval boundary, AI failure path, and state changes. These directly address the Assignment 2 request to align architecture with course models and include a behavior diagram.

## Traceability and evidence

| Stakeholder need | Implemented behavior | Verification |
| --- | --- | --- |
| Clear original report and entry preference | Required intake fields and explicit entry choice | Empty and invalid-entry tests |
| Staff retain authority | AI only saves a candidate, staff confirm priority and assignment | AI-never-approves test |
| Traceable drafting | Exact source quotes, original text retained | Unsupported-quote test |
| Continue during AI failure | Manual workbench path | Complete-manual-workflow test |
| Consistent handoff and status | Versioned transitions and transactional events | Duplicate approval, stale AI, and invalid completion tests |
| Visible progress | Resident status reads confirmed case state | UI walkthrough |

## Limits and design decisions

The local view selector simulates roles. It does not authenticate users or enforce production role-based authorization. SQLite provides a persistent local demonstration with transactional updates and optimistic version checks. Events are append-only through this application, but not tamper-evident against a person with database access. The review target is a 24-hour demonstration policy, not a verified property service commitment. The keyword safety prompt can over-flag text and miss paraphrases. An exact quote check establishes quote provenance but does not prove that every summary claim is supported. Staff must inspect the original report. Image intake, property integrations, real notifications, production identity, deployment security, and operational outcome measurements remain future work.

AI assisted with implementation, tests, and diagrams. Candidate output is reviewed and validated. We retained human assignment and priority control and rejected automatic dispatch or appointment promises. No reduction in repair delays or clarification calls is claimed from this classroom demonstration.
