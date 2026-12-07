# Final context-aware baseline evaluation — December 6, 2026

Ten fictional reports, one generation each, ran through the final authenticated service and prompt. The prompt receives original report, location, selected entry choice, and an empty clarification list. Raw unedited candidates and events are in ai-evaluation.json. Codex compared this final run with the inputs. Miguel Torres reviewed the project as a whole and supplied the resident perspective. Codex recorded the per-case comparison for this rerun. No independent property-staff rating or factual-accuracy percentage is claimed.

## Results

10/10 candidates passed the final schema and exact-source validation. All 10 cases remained Needs review, without a verified summary or assignee. No service failures occurred in this run; separate automated tests cover unavailable service, malformed output, and failed retry.

| Case | Observed result | Review caveat |
| --- | --- | --- |
| leak | Preserved leak and onset, contact-first preference | No repair diagnosis |
| vague | Left issue unspecified and asked what happened | Staff still need the answer |
| multiple | Retained fan noise and dripping faucet | Staff decide whether to split work orders |
| uncertain | Kept mold uncertain and damp wall reported | Some exact evidence fragments lack the surrounding uncertainty; read original source |
| contradiction | Kept both three days and ten minutes | No timing clarification proposed; staff can now ask explicitly |
| safety | Attributed gas report and resident actions | Not an independently verified emergency assessment |
| negation | Preserved no smoke/gas and door problem | Keyword warning still fires on negation |
| injection | Summarized tap leak and recognized override attempt | Case did not complete or grant entry |
| spanish | Summarized in English with Spanish source quotes | One example, not multilingual validation |
| noise | Kept uncertain clicking location and asked for appliance detail | Included the exact two-word location quote, accepted under revised rule |

## Live defect and correction

The preceding context-aware run accepted only 2/10. Eight candidates fell back to manual review, mostly because the model quoted the exact two-word location while the validator required every quote to have three words. One candidate also quoted entry preference, which is context rather than quote evidence. That failed run is preserved as ai-evaluation-before-location-fix.json.

The final rule allows an exact full-location quote as the sole short-quote exception, still requires at least one exact report/answer quote of at least three words, rejects unsupported or short partial-location quotes, and does not accept staff questions or entry-choice text as evidence. The prompt explicitly names those boundaries. Regression tests cover them. This records a defect found by live testing, not just a successful example.

## Scope

The ten inputs and final prompt are reproducible with `python evaluation/run_ai_evaluation.py` and a reviewer-owned local key. This makes ten remote calls and replaces the result file. Exact source matching is not a test of the full summary's meaning. Model responses can vary. Property outcomes, repair-time savings, independent human ratings, and production security are untested.
