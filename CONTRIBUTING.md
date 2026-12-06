# Contributing

Use fictional maintenance descriptions. Keep keys, local databases, and resident information outside commits. Explain the workflow requirement behind a proposed change and add a regression test for changes to approval, source verification, or case transitions.

Run `python -m unittest discover -s tests -v` and `python -m unittest discover -s ui_tests -v` before proposing a change. The UI test needs the dependencies in requirements.txt. Check the Mermaid diagrams and README against changed behavior.

Open an issue describing a reproducible defect or submit a pull request with the change and verification evidence. Deployment involving real residents requires authentication, authorization, privacy review, and property-specific operating policies beyond this classroom prototype.
