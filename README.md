# Apartment Maintenance Request Review

A local CEN4010 prototype for apartment residents and maintenance coordinators. It turns a fictional resident report into a source-linked AI candidate, then requires staff review before priority, assignment, or completion. The scenario continues the resident experience and property-manager interview documented in Assignments 1 and 2. Operational benefits have not been measured.

Repository: https://github.com/MiguelTorresFAU/cen4010-maintenance-review

## Architecture

The course's Case and Workflow Intelligence responsibilities are implemented inside one Streamlit application and one SQLite database. Queue access is a query. The deadline/SLA element is a passive 24-hour demo review-target check when staff open a case. Events are recorded by intake, drafting, approval, and status updates. They are append-only through this application, without cryptographic tamper resistance.

```mermaid
flowchart TD
    R[Resident intake view] --> I[Case Intake: Workflow.create]
    I --> S[(Case Record and State Store: SQLite cases and events)]
    I --> P[Deterministic safety prompt]
    H[Human Workbench: staff review] --> O[Workflow Orchestrator: request_draft]
    O --> G[Gemini candidate generation]
    G --> V[Schema and source-quote checks]
    V -->|Valid candidate| S
    O -->|Generation or validation failure| S
    S -->|Source and candidate| H
    H -->|Explicit priority and approval| A[Workflow.approve / version check]
    A --> S
    S --> Q[Task and Queue Service: Workflow.queue / query]
    Q --> H
    S --> M[Deadline and SLA Monitor: passive check on case open]
    M --> H
    V -->|Invalid candidate| S
    H --> P
    H --> T[Workflow.advance / permitted status transitions]
    T --> S
    S --> AUD[Outcome and Audit Record: SQLite events readout]
    S -->|Requested by resident view| U[Staff-confirmed status]
```

## Request and review sequence

```mermaid
sequenceDiagram
    actor Resident
    participant App as Streamlit views
    participant Flow as Workflow
    participant Store as SQLite cases and events
    participant AI as Gemini
    actor Staff
    Resident->>App: Submit fictional report and entry preference
    App->>Flow: create
    Flow->>Store: Case Needs review and submission event
    Staff->>App: Prepare candidate
    App->>Flow: request_draft(case, version)
    Flow->>Store: Read source and verify version
    opt Client configured and case version current
        Flow->>AI: Source text and drafting instructions
        AI-->>Flow: JSON candidate or error
    end
    Flow->>Flow: Validate schema and exact source quotes
    alt Valid candidate and unchanged version
        Flow->>Store: Save candidate and event
    else Generation or validation failure
        Flow->>Store: Record reason and preserve any prior candidate
    else Version conflict
        Flow-->>App: Reject stale update and ask to reload
    end
    App-->>Staff: Original text, candidate, entry preference
    Staff->>App: Edit summary, choose priority and assignee, confirm
    App->>Flow: approve(case, version, verified values)
    Flow->>Store: Atomic assignment and attributed event
    Resident->>App: Request status view
    App->>Store: Read staff-confirmed status
    App-->>Resident: Display status and verified summary
    Staff->>App: Mark In progress, then Completed
    App->>Flow: advance with expected version
    Flow->>Store: Validate transition and update case and event atomically
```

## Case lifecycle

```mermaid
stateDiagram-v2
    [*] --> NeedsReview: resident submits
    NeedsReview --> NeedsReview: AI candidate or manual fallback
    NeedsReview --> Assigned: staff verification and explicit approval
    Assigned --> InProgress: staff starts work
    InProgress --> Completed: staff confirms completion
    Completed --> [*]
```

## Run locally

Requires Python 3.10 or newer. The verified package versions and model alias are in [evidence/environment.txt](evidence/environment.txt).

```sh
git clone https://github.com/MiguelTorresFAU/cen4010-maintenance-review.git
cd cen4010-maintenance-review
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

On Windows, activate the environment with `venv\Scripts\activate`. Open the local URL printed by Streamlit, normally http://localhost:8501.

For live drafting, copy `.env.example` to `.env` and set your own `GEMINI_API_KEY`. This file and local records are ignored by Git. Only the description is sent to Google Gemini when staff request drafting. Use fictional descriptions and locations. Without a key, staff can demonstrate the manual path. Missing or invalid model output and client failures preserve manual review.

## Demonstration

1. Choose Resident intake. Submit “Water is dripping beneath the kitchen sink. It started this morning.” Use Fictional kitchen and Contact resident first.
2. Choose Staff workbench. Prepare a candidate, then compare the summary and source quotes with the original. AI saving leaves the case in Needs review.
3. Edit the verified summary if needed, explicitly choose priority, enter Demo technician, check verification, and approve.
4. Choose Resident status to inspect staff-confirmed progress. The app does not invent an appointment.
5. Return to Staff workbench and mark In progress, then Completed. Inspect the event history.
6. For the exception path, enable Demonstrate AI service failure before drafting. Staff can continue manually, and a prior candidate is retained if one exists.

## Verification and traceability

```sh
python -m unittest discover -s tests -v
python -m unittest discover -s ui_tests -v
```

The final verification includes 12 workflow tests, one isolated UI walkthrough, and a ten-case synthetic live Gemini evaluation. [Workflow output](evidence/workflow-tests.txt), [UI output](evidence/ui-tests.txt), and [original live example](evidence/live-ai.json) record actual runs. The broader [ten-case output](evidence/ai-evaluation.json) and [review](evidence/ai-evaluation-review.md) include vague, multi-issue, uncertain, contradictory, safety, negated, adversarial, Spanish, and noisy reports. All ten candidates passed mechanical validation and left cases awaiting staff review. Negated safety language triggered a false-positive warning, one question repeated entry context, and timing clarification remained incomplete. These findings are not a factual-accuracy score. Repeat with `python evaluation/run_ai_evaluation.py` after configuring your own key. The UI test uses a temporary database. A live model alias can change upstream, so model text may vary.

| Requirement | Implementation | Specific evidence |
| --- | --- | --- |
| FR-01 Explicit source and entry preference | `Workflow.create` | `test_empty_and_missing_entry_rejected` |
| FR-02 Source-linked candidate | `request_draft`, `save_draft` | `test_unsupported_quote_rejected_without_state_change`, `test_orchestrator_rejects_invalid_candidates` |
| FR-03 Staff authority | Empty priority selection and explicit approval | `test_ai_never_approves`, `test_priority_requires_explicit_value` |
| FR-04 Manual fallback | Preserve candidate and record failure reason | `test_complete_manual_workflow`, `test_failed_retry_preserves_candidate` |
| FR-05 Valid case lifecycle | `approve`, `advance` with versions | `test_duplicate_approval_rejected`, `test_cannot_complete_before_assignment`, `test_stale_valid_candidate_is_rejected` |
| FR-06 Confirmed resident status | Resident status view | `test_manual_failure_approval_and_completion` in UI tests |
| QA-01 State consistency | SQLite transactions and optimistic versions | Duplicate approval, stale update, and lifecycle tests |
| QA-02 Inspectable evidence | Original text, quoted evidence, and attributed events | Source rejection tests and `evidence/ai-evaluation.json` and its review |
| QA-03 Reproducibility and privacy | Local setup and fictional records; ignored keys and database | README run path, isolated UI test, and `.gitignore`; production privacy remains open |
| Additional safety heuristic | Word-boundary matching | `test_safety_terms_and_false_positive`; paraphrase coverage remains limited |

## Controls and limitations

The role selector simulates views. It does not authenticate users or enforce production authorization. Demo actor labels are not verified identities. The local SQLite file is for fictional records. No notifications, entry actions, spending, or emergency dispatch are executed.

The safety prompt can miss paraphrases and flag harmless context. Staff must confirm priority under real property policy before deployment. The passive review target is not an operational monitoring service or a property response-time commitment.

A candidate needs the expected fields, bounded lengths, and exact quotes of at least three words from the source. These checks establish quote provenance, not the truth of every summary claim. Staff must inspect the original. The model sees only the description, so it may ask redundant questions about entry preferences already captured by intake.

Image intake, real integrations, production identity, encryption and retention policy, deployment security, and real-resident evaluation remain future work. The UI is a bounded demonstration and should not be exposed as a production resident portal.

## AI assistance and review decisions

Codex assisted with implementation, tests, diagrams, and documentation. Claude performed a second read-only code review. The review exposed a failed-retry draft-loss bug and a preselected priority. Regression tests now verify that a failed retry preserves a good candidate and that staff choose priority explicitly. We rejected automatic dispatch and AI-confirmed appointments, retaining human approval. The implementation and report distinguish measured test behavior from unmeasured property outcomes.

## License and contributions

MIT license. See [LICENSE](LICENSE) and [CONTRIBUTING.md](CONTRIBUTING.md). Use fictional cases, keep credentials out of changes, and verify workflow and UI behavior before proposing modifications.
