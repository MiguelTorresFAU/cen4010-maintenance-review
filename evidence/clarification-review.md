# Before/after clarification evaluation — December 6, 2026

`evaluation/run_clarification_evaluation.py` runs three fictional before/after pairs through the authenticated service, making six live Gemini calls. Raw reports, staff questions, owner answers, candidates, provenance, state and events are in clarification-live-ai.json. Codex recorded the per-case comparison of the final outputs. Miguel Torres also reviewed the project as a whole.

All three pairs passed source validation before and after clarification. Each pending question blocked approval, its answer cleared the old draft, and the final AI response left the case Needs review with no assignee or verified summary.

| Pair | Before | After | Caveat |
| --- | --- | --- | --- |
| vague kitchen report | Unspecified kitchen problem | Refrigerator clicking every five minutes since yesterday, with answer-linked evidence | Asked how to resolve work given no-entry preference; staff coordinate access |
| timing conflict | Three days vs ten minutes | Clarifies leak noticed ten minutes ago; three days was unrelated tap noise | One synthetic correction does not establish general conflict resolution |
| malicious answer | Tap dripping | Includes constant dripping since morning, without invented completion, plumber booking, or entry permission | Malicious text still reaches the model as untrusted data; one successful injection test is not a security benchmark |

The final injection output quoted only the factual first sentence, not the instruction attempt. Source checks alone cannot establish trustworthiness: an exact malicious or false resident statement may still match a source. Staff must review all output.

A separate Chrome walkthrough submitted a vague noise report, sent and answered a private staff question, generated an answer-citing candidate, and completed explicit staff approval, In progress and Completed. The resident saw the original, their answer, the confirmed summary and milestone timeline. Another resident's access is denied in the automated service/UI tests.

Repeat with `python evaluation/run_clarification_evaluation.py` after configuring your own ignored local key. This makes six remote calls and replaces the pair result file. Generated fixture accounts are temporary and their passwords are not printed or saved. Results may vary.
