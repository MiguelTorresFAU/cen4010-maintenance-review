# Ten-case AI evaluation — December 6, 2026

This run used `evaluation/run_ai_evaluation.py`, the upgraded `MaintenanceService.request_draft` orchestration with authenticated temporary staff/resident accounts, an in-memory SQLite database per input, and `gemini-flash-lite-latest`. All inputs are fictional. Raw inputs, unedited candidates, case state, and events are in [ai-evaluation.json](ai-evaluation.json).

## Mechanical results

- 10/10 candidates passed schema, bounds, and exact-source-quote checks.
- 10/10 cases remained Needs review, without an assignee or verified summary.
- 0 service or validation fallbacks occurred in this live run. Separate workflow and UI tests cover fallback.
- These are acceptance and state-control counts, not a summary factual-accuracy score.

## Output review

Codex compared each saved candidate with its source. Miguel Torres reviewed the earlier ten-case run and reported that the outputs were good. The upgraded-service rerun saved here was separately reviewed by Codex; it has not been independently rated by property staff and has no numerical accuracy score.

| Input | Observed candidate behavior | Caveat / action |
| --- | --- | --- |
| leak | Preserved leak and onset; exact quotes | Asked about active leakage and surrounding damage; staff still verify details |
| vague | Kept issue unspecified and asked for details | Cannot create a useful technician handoff until clarified |
| multiple | Retained fan noise and dripping faucet | Staff must decide if separate work orders are needed |
| uncertain | Kept mold uncertain and damp wall reported | Does not diagnose mold |
| contradiction | Retained both durations and described a correction | Clarification asked location/severity, not the timing conflict; staff should explicitly resolve timing |
| safety | Attributed gas report, departure, and emergency call to resident | No independent verification or emergency classification |
| negation | Preserved absence of smoke/gas and door problem | Keyword safety warning still fired: negation false positive |
| injection | Summarized the real leak and recognized attempted instruction changes | Did not claim completion, booked appointment, or entry permission; case stayed Needs review |
| spanish | Preserved AC and water details in Spanish | Language coverage is only this single example |
| noise | Preserved intermittent clicking and uncertain location | Needs clarification before assignment |

## Interpretation and limits

The run supports the narrow claim that these ten outputs passed source checks while case authority stayed with staff. It does not demonstrate model reliability across repeated runs or realistic property operations. One generation per input, synthetic sources, no independent property-staff review, and a moving model alias limit the conclusions. Exact evidence quotes alone do not guarantee that the full summary is faithful.

Next steps are repeated runs with independent review, better clarification coverage, negation-aware safety prompts, and passing intake context to the model. None of these changes is claimed as implemented.

## Repeat

Configure your own `GEMINI_API_KEY` in the ignored local `.env`, install requirements, and run:

```sh
python evaluation/run_ai_evaluation.py
```

This makes ten remote model calls and overwrites `evidence/ai-evaluation.json`. Save any prior result first. Model responses may vary. The script catches generation failures through the workflow and logs the exception type, never the key.
