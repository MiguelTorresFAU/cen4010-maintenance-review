# Contributing

Use fictional maintenance descriptions. Keep keys, local databases, and resident information outside commits. Explain the workflow requirement behind a proposed change and add a regression test for changes to approval, source verification, or case transitions.

Run `python -m unittest discover -s tests -t .` and `python -m unittest discover -s ui_tests -t .` before proposing a change. Changes to accounts, sessions, or access rules need a test that a signed-out, forged, or wrong-role token is refused. Never commit real or reusable credentials; tests generate fictional passwords per run. The UI test needs the dependencies in requirements.txt. Changes to clarification rules need tests for the owning resident, another resident, and a wrong-role caller. Check the Mermaid diagrams and README against changed behavior.

Open an issue describing a reproducible defect or submit a pull request with the change and verification evidence. Deployment involving real residents requires authentication, authorization, privacy review, and property-specific operating policies beyond this classroom prototype.
