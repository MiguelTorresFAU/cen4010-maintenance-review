# Apartment Maintenance Requests

A local CEN4010 prototype for apartment residents and maintenance staff. Residents sign in, report an issue with an explicit entry choice, and follow their own requests. Staff sign in to a filtered queue, compare a source-checked AI candidate with the original report, and approve, assign, and complete work. Operational benefits have not been measured.

Repository: https://github.com/MiguelTorresFAU/cen4010-maintenance-review

This final version replaces the earlier simulated role selector with real local accounts and server-side authorization. It remains a local classroom demonstration, not a deployed or production-secured system.

## Architecture

The course's Case and Workflow Intelligence responsibilities live in one service class, `service.MaintenanceService`, over one SQLite database. The Streamlit page only presents data. Every read and write passes through the service, which resolves the caller's session token and enforces role and ownership rules.

```mermaid
flowchart TD
    subgraph UI["Streamlit app.py: presentation only, holds an opaque token"]
        L["Sign in and resident registration"]
        RV["Resident: intake with explicit entry choice, My requests"]
        SV["Human Workbench: queue filters, review, approval, status"]
    end
    CLI["manage.py create-staff (local, getpass)"]
    subgraph SVC["Service layer: service.MaintenanceService"]
        AU["Identity: scrypt verify, lockout, session issue"]
        AZ["Session check: token hash to user id and role from database"]
        I["Case Intake: submit_request"]
        Q["Task and Queue Service: queue, queue_counts"]
        O["Workflow Orchestrator: request_draft, approve, advance"]
        RR["Resident reads: my_requests, get_request, timeline"]
        V["Schema and exact-quote checks"]
        M["Deadline and SLA Monitor: overdue computed in queue and counts"]
    end
    subgraph DB["SQLite maintenance.sqlite3"]
        U[("users: scrypt hashes, roles")]
        SE[("sessions: SHA-256 token hashes, expiry")]
        C[("cases: Case Record and State Store, owner, version")]
        E[("events: Outcome and Audit Record, append-only triggers")]
    end
    G["Gemini candidate generation"]
    L -->|username and password| AU
    AU --> U
    AU -->|new token| SE
    CLI --> U
    RV -->|token and request data| AZ
    SV -->|token, action, expected version| AZ
    AZ --> SE
    AZ -->|resident role, own cases only| I
    AZ -->|resident role, own cases only| RR
    AZ -->|staff role only| Q
    AZ -->|staff role only| O
    I -->|case and event in one transaction| C
    I --> E
    O --> G
    G --> V
    V -->|valid candidate or recorded failure| C
    O -->|version-checked change and event| E
    Q --> C
    M --> C
    RR -->|milestone events only| E
```

## Request and review sequence

```mermaid
sequenceDiagram
    actor Resident
    actor Staff
    participant App as Streamlit app
    participant Svc as MaintenanceService
    participant DB as SQLite
    participant AI as Gemini
    Resident->>App: Sign in with username and password
    App->>Svc: login
    Svc->>DB: Check lockout, verify scrypt hash
    Svc->>DB: Store SHA-256 hash of a new session token
    Svc-->>App: Opaque token, kept in server-side session state
    Resident->>App: Location, description, explicit entry choice
    App->>Svc: submit_request(token, report)
    Svc->>DB: Resolve token to resident, insert owned case and event in one transaction
    Staff->>App: Sign in, filter queue, open request
    App->>Svc: queue(token, filters), get_request(token, id)
    Svc->>DB: Resolve token, require staff role
    Staff->>App: Prepare AI candidate
    App->>Svc: request_draft(token, id, version, client)
    alt Stale version or case already approved
        Svc-->>App: Reject before any AI call
    else Current version
        opt AI client configured
            Svc->>AI: Description and drafting instructions
            AI-->>Svc: JSON candidate or error
        end
        Svc->>DB: Re-check the session after generation
        alt Valid schema and exact quotes, version unchanged
            Svc->>DB: Save candidate and event
        else Service or validation failure
            Svc->>DB: Record reason, keep any prior candidate
        else Session ended or version changed
            Svc-->>App: Reject the write
        end
    end
    Staff->>App: Verify summary, choose priority and assignee, confirm
    App->>Svc: approve(token, id, version, values)
    Svc->>DB: Require staff, set Assigned and attributed event atomically
    Staff->>App: Mark In progress, then Completed
    App->>Svc: advance(token, id, version, next status)
    Svc->>DB: Version-checked transition and event
    Resident->>App: Open My requests
    App->>Svc: my_requests(token), timeline(token, id)
    Svc->>DB: Only cases owned by the session user, milestone events only
    Svc-->>App: Status, staff-confirmed summary, progress timeline
```

## Case lifecycle

```mermaid
stateDiagram-v2
    [*] --> NeedsReview: signed-in resident submits with explicit entry choice
    NeedsReview --> NeedsReview: staff requests AI candidate or failure is recorded
    NeedsReview --> Assigned: staff verifies, chooses priority and assignee, approves
    Assigned --> InProgress: staff starts work
    InProgress --> Completed: staff confirms completion
    Completed --> [*]
    note right of NeedsReview
        Overdue when the 24-hour demo review target passes.
        Every transition is staff-only and version-checked.
    end note
```

## Trust boundary

- **What the page holds.** After sign-in, Streamlit's server-side session state holds a random 256-bit token. It is not placed in the URL or a cookie by this app. Refreshing the browser starts a new Streamlit session, so you sign in again.
- **What the service trusts.** Public service methods take that token, never a role, user id, or resident id. The service hashes the token with SHA-256, looks it up in `sessions`, checks its 8-hour expiry, and loads the user's id and role from `users`. Passing a dictionary such as `{'role': 'staff'}`, a number, or an altered token fails with `AuthError`.
- **Ownership.** Resident reads filter by the session user's id inside the SQL query. Another resident's request and a nonexistent request raise the same `NotFound`. Residents see a reduced view without the AI candidate, AI state, assignee, or internal event detail.
- **Roles.** `submit_request` and `my_requests` require a resident. Queue, drafting, approval, and status changes require staff. Staff accounts are created only by `python manage.py create-staff`, which prompts with `getpass`. The web app offers resident registration only, and its registration call has no role parameter. The database rejects roles other than `resident` and `staff`.
- **Passwords.** `hashlib.scrypt` (n=2^14, r=8, p=1) with a 16-byte random salt per password, compared in constant time. Unknown usernames cost the same hashing work as wrong passwords. Five failed sign-ins lock an account for five minutes.
- **Integrity.** State changes and their events are written in one transaction. Approval, drafting, and status changes require the expected version, so stale screens cannot overwrite newer work. Database triggers block edits to the original report and any update or deletion of events. Drafting re-checks the session after the model call, so signing out during generation prevents the write.

## Run locally

Requires Python 3.10 or newer.

```sh
git clone https://github.com/MiguelTorresFAU/cen4010-maintenance-review.git
cd cen4010-maintenance-review
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python manage.py create-staff
streamlit run app.py
```

On Windows, activate with `venv\Scripts\activate`. `create-staff` asks for a username, display name, and a password of at least 10 characters without echoing it. The app stores data in `maintenance.sqlite3` in this folder (ignored by Git). Set `MAINTENANCE_DB` to use another file.

For live drafting, copy `.env.example` to `.env` and set your own `GEMINI_API_KEY`. Only the description is sent to Google Gemini, and only when staff request a candidate. Without a key, drafting records a failure and staff continue manually.

## Demonstration

1. Run `python manage.py create-staff` and create a fictional staff account.
2. In the app, open **Create resident account** and register two fictional residents.
3. Sign in as the first resident. Under **Report an issue**, enter a location and description. Submitting without choosing an entry option is rejected. Choose one and submit.
4. Sign out and sign in as the second resident. **My requests** shows none of the first resident's requests.
5. Sign in as staff. Review the counts, then filter by status, priority, search text, overdue, or safety flag. Open the request.
6. Click **Prepare AI candidate**, or tick **Demonstrate AI service failure** first to show the manual path. Compare the candidate with the original report.
7. Edit the summary, choose a priority and assignee, tick the verification box, and approve. Then mark it In progress and Completed. Open **Event history** to see attributed events.
8. Sign in as the first resident to see the progress bar, the staff-confirmed summary, and the milestone timeline.

## Tests

From this folder:

```sh
python -m unittest discover -s tests -t . -v
python -m unittest discover -s ui_tests -t . -v
```

`tests/` exercises the service directly: password storage, sessions, expiry, lockout, forged and signed-out tokens on every operation, cross-resident isolation, staff-only mutations, the session check after generation, queue filters and counts, persistence across restarts, the staff CLI, and the drafting, approval, version, and atomicity rules. `ui_tests/` drives the real `app.py` with Streamlit's AppTest against a temporary database with AI disabled. It covers sign-in, registration, explicit entry choice, resident privacy, the staff manual path to completion, switching requests without carrying form input, and sign-out clearing state. Fixtures create fictional accounts with passwords generated for each run. No credentials are stored in the repository.

| Requirement | Implementation | Evidence |
| --- | --- | --- |
| FR-01 Explicit report and entry choice | `submit_request`; radio with no default | `test_invalid_transitions_and_inputs`, `test_resident_registers_submits_with_explicit_entry_and_sees_only_own` |
| FR-02 Source-linked candidate | `request_draft`, `validate_candidate` | `test_valid_candidate_never_approves`, `test_invalid_candidates_fall_back_to_manual_review` |
| FR-03 Staff authority | Staff-only mutations; priority has no default | `test_resident_cannot_use_staff_operations`, `test_staff_manual_failure_approval_and_resident_completion` |
| FR-04 Manual fallback | Failure recorded, prior candidate kept | `test_manual_failure_path_to_completion`, `test_failed_retry_keeps_prior_candidate` |
| FR-05 Case lifecycle | Version-checked `approve` and `advance` | `test_version_conflicts_reject_stale_writes`, `test_case_changed_during_generation_is_not_overwritten` |
| FR-06 Private resident status | Owner-filtered reads, milestone timeline | `test_resident_cannot_read_another_residents_request`, `test_resident_view_hides_internal_fields` |
| FR-07 Staff queue | Status, priority, search, overdue, and safety filters with counts | `QueueTests` |
| QA-01 State consistency | Transactions, versions, append-only triggers | `test_state_change_and_event_are_atomic`, `test_original_report_and_events_are_protected_in_database` |
| QA-02 Authentication and authorization | scrypt, hashed session tokens, expiry, lockout | `SessionTests`, `test_logged_out_and_forged_tokens_are_denied_everywhere` |
| QA-03 Persistence and reproducibility | SQLite file, CLI bootstrap, generated test fixtures | `PersistenceTests`, `ManageCliTests` |

The upgraded authenticated service was verified on December 6 with 38 service tests, 7 interface tests, a fresh dependency installation, and a real Chrome walkthrough including live Gemini drafting. The [clean setup evidence](evidence/clean-setup.txt) records the separate install and test runs.

The [ten-case live AI evaluation](evidence/ai-evaluation.json) was rerun through this version's authenticated service with throwaway in-memory accounts. All ten candidates passed mechanical quote/schema checks and left cases awaiting staff approval. [Review notes](evidence/ai-evaluation-review.md) distinguish observed behavior from factual-accuracy claims. The keyword warning still flags negated safety terms, and the timing-conflict case needs staff clarification. Run `python evaluation/run_ai_evaluation.py` with your own key to repeat; this makes ten model calls and replaces the result file. `evidence/live-ai.json` records the earlier pre-account prototype's single example for continuity.

## Limitations

- Local classroom prototype only. There is no HTTPS, deployment hardening, network-level rate limiting (only the per-account lockout), password reset or change, account disabling, or staff administration screen.
- The lockout message reveals that an account exists once it is locked. Sign-in errors are otherwise identical for unknown users and wrong passwords.
- Anyone with access to the SQLite file or the Python process can bypass these checks. The triggers block accidental edits through SQL but are not tamper-evident.
- Streamlit session state ends on browser refresh. Sessions also expire after 8 hours. Signing out deletes the server-side session.
- Residents register themselves and nothing verifies that they live at the property. Staff roles are only as trustworthy as whoever runs `manage.py`.
- The keyword safety flag misses paraphrases and fires on negations such as "no gas smell". Exact quotes show provenance, not that the whole summary is correct. The model sees only the description, so it may ask about entry permission already collected.
- The 24-hour review target is a demonstration policy computed when the queue is read. Nothing runs in the background, and no notifications are sent.

## AI assistance

Claude implemented this upgrade at the author's request. Codex reviewed it independently and reported two UI defects that were fixed and regression-tested: approval and status buttons did not confirm success, and review form inputs could carry over between requests. Codex also suggested re-checking the session after generation, which was added. The final PDF describes the implemented version and its evaluation. Miguel Torres reviewed the earlier evaluation outputs; Codex reviewed the rerun outputs and performed the independent Chrome checks.

## License and contributions

MIT license. See [LICENSE](LICENSE) and [CONTRIBUTING.md](CONTRIBUTING.md).
