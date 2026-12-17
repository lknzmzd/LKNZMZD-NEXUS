# Security policy

Development preview only. Run on localhost. Local authentication is implemented; see docs/AUTH.md. Not suitable for public exposure.

Never put secrets, private logs, employer data, production host details or runtime credentials in Git. Report suspected security issues privately to the repository owner via GitHub rather than posting sensitive details publicly.

Future release gates: scoped credentials, authentication and authorization, isolated workers, human-approved production changes, secret scanning, dependency review, audit logs, recovery tests, and documented data retention. No self-hosted runner on a production host.

Local task control uses a persistent SQLite database with authenticated labels for new API actions and unverified legacy labels. Browser writes require same-origin checks and a custom header; these do not authenticate local users. Keep loopback-only, protect and back up the runtime database, and never enter secrets in task descriptions. Only the fixed metadata check is available; no AI or arbitrary code execution.

The v0.5 fixed plan checker does not execute task instructions. Its elapsed-time accounting is not hard isolation; do not extend it to arbitrary code or paid providers without a separate sandbox, authentication and enforced resource controls.

The standalone sandbox prototype is for a trusted disposable Linux worker or hosted CI VM only. Do not give the application Docker daemon access or use this standard Docker prototype to execute untrusted generated code. See docs/ISOLATION_RESEARCH.md for the residual risks and deployment gates.

 v0.5.3 adds a disabled-by-default local bearer-authenticated dispatch protocol with independent account approval and one-time leases. The web service never launches Docker. Do not enable on a production host or expose over a network. Reports authenticate a credential holder, not independently attest execution. See docs/DISPATCH.md.

 Advanced runtime feasibility tests never authorize generated code; explicit runtime selection and inspected configuration are not independent attestation. No remote worker access.

 Host-native diagnostics are experimental, local and never authorize generated code. Sampled limits do not prove whole-runtime coverage or independent attestation. See docs/HOST_EVIDENCE.md.

 v0.5.7 read-only planning sends only explicitly reviewed static public registry metadata and operator text to the fixed OpenAI Responses endpoint. No automatic context retrieval or tools. Provider disabled by default; local request caps are not a dollar cap. Model results are untrusted and cannot authorize execution. See docs/AI_PLANNING.md.

 v0.5.8 adds optional anonymous public Git object reads, explicit file selection, strict path/type/size/secret checks and re-fetch before digest verification. No GitHub token is used by this collector. Filters are not DLP; operator review remains mandatory.

 v0.5.9 adds an optional evidence-review schema. Exact line excerpts are verified against approved source, but findings remain unverified hypotheses. The browser only prefills an editable task form after an explicit click; task creation and approval remain separate. No model execution authority.

 v0.6.0 adds local signed, short-lived review receipts and explicit retention of selected public findings. Separate reviewer accounts decide on exact revisions; acceptance does not authorize execution. See docs/INDEPENDENT_REVIEW.md.

 v0.6.1 AI critique is separately opt-in, read-only and bound to the exact pending review revision; same-model agreement is not independent proof. No automatic decision or execution.

 v0.6.3 synthesis uses only retained local records and explicit human notes. No provider calls, inferred consensus, task mutation or execution permission. Snapshot hashes are consistency checks, not independent signatures.

 v0.7.0 memory is explicitly curated and local. AI references remain unverified, link to exact review revisions and cascade on source deletion. Separate-account verification records are human attestations, not automated fact checks. No implicit AI retrieval or provider transfer.
