# v0.5.3 — Independently approved local worker dispatch

## Scope and trust boundary

A persistent queue now connects the authenticated local control plane to a separately invoked, **trusted fixed-check worker**. It is disabled unless both NEXUS_WORKER_TOKEN and NEXUS_WORKER_IMAGE_ID are configured at service startup. No background worker, Docker daemon access in the web service, arbitrary command, source checkout, provider call or GitHub write is enabled. The native worker client only contacts HTTP loopback 127.0.0.1:8000, with proxies and redirects disabled. Do not expose it through a proxy, tunnel, remote listener or production host. Remote worker mTLS and hard aggregate runtime quotas remain open.

## Approval and immutable envelope

Create a task with one account, approve with a distinct account, request the fixed run and approve that run with distinct accounts. The run requester can request a dispatch only while the original run is ready. This atomically cancels the in-process run with an explicit superseded_by_dispatch event, so the two execution paths cannot both execute. One dispatch per task; create a new task for retries. Legacy or same-account approvals cannot authorize dispatch. A reviewer or admin who is neither the task creator nor dispatch proposer must review the exact envelope and approve its SHA-256 digest. The server validates roles independently of the UI; an administrator cannot bypass this check merely by being admin. This separates **accounts**, not proof of two different humans; local filesystem/account provisioning is trusted. Earlier authenticated approvals are historical decisions, not automatically revoked by a later role/password change.

The versioned canonical JSON envelope includes job/task/run UUIDs, repository allowlist entry, operation, fixed policy ID, reviewed immutable image ID, plan, plan hash, bounded timeout, and deadline. The server generates it; the user cannot set a command, mount, URL, image, network or credentials. Approval, claim and report recompute the hash and validate against the current task and run, allowlist, image and policy. Changing a task or image invalidates dispatch. A pending job expires 15 minutes after proposal.

## Lease and result semantics

SQLite schema v4 preserves prior tasks, runs and actor history. The queue uses BEGIN IMMEDIATE transactions for atomic claim and terminal transitions. A worker receives a random one-time 150-second lease token; only its SHA-256 hash is stored. One global lease window is permitted; the original window remains reserved even after cancellation or reporting. No automatic retry or lease extension. A job with less than 150 seconds remaining is not claimable. Expiry is recovered on successful dispatch requests and no stale report is accepted. A parent cancellation atomically invalidates an active dispatch. Closing the parent is blocked while dispatch is active; refresh dispatch to recover expiry. Cancellation revokes result acceptance, not instantaneous container termination. A crashed worker or daemon failure can leave an orphan; no claim of aggregate host isolation or guaranteed cleanup.

Worker authentication is independent of browser login: bearer token with at least 256 bits of random entropy, no cookie, Origin, fetch metadata or forwarding headers; loopback peer only. The worker credential is environment-managed and never returned to browsers. Claims bind to its digest; rotation requires stopping/restarting the service and worker with a new token. An old outstanding lease cannot be completed by a newly configured credential and must expire. Pending/queued jobs retain approved image policy; cancel them if the image policy changes. Do not reuse tokens or store them in Git. Use a single native server process with proxy headers disabled. TLS and stronger per-worker identities are required before remote access.

A fixed check report must match the lease, approved envelope digest, image, timeout, exact result schema, all 15 probes, and verified cleanup for a passing report. A failure is separately recorded. Terminal states are **reported** or **failed**, not AI success. The report is authenticated as coming from the local credential holder but is not independently attested; a malicious trusted worker with a valid lease could fabricate observations. Replay, cross-job use, expired and cancelled submissions are rejected, but the protocol does not guarantee truthful results from a compromised credential holder.

## Disposable Linux VM demonstration only

Do not use the work laptop, production server or a VM containing private repositories or real credentials. Install requirements, build the trusted fixed worker from the pinned base as documented in SANDBOX.md, and provision two distinct accounts (operator and reviewer) using the existing CLI. Keep the token out of command history; from a local shell generate it into the environment:

```sh
export NEXUS_WORKER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export NEXUS_WORKER_IMAGE_ID="$(cat /tmp/nexus-worker-id)"
python -m uvicorn nexus.app:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Sign in on the disposable VM as operator, create the task, have the reviewer approve it, request the run, have the reviewer approve the run, request isolated dispatch as operator, then have the reviewer approve its exact digest. Run the separate worker client once from an environment securely provisioned with the same token and image ID:

```sh
python -m sandbox.dispatch_client --acknowledge-disposable-host
```

No automatic polling or retry. Refresh the task detail to inspect the report and audit. Ordinary Windows dashboard use needs no token, image or Docker. Backup the data directory with the app stopped before upgrading; v0.5.2 cannot read schema v4.

## API

Authenticated browser endpoints: GET/POST /api/tasks/{uuid}/dispatch; POST /api/tasks/{uuid}/dispatch/decision (approve or cancel, note, envelope_hash for approval). Worker-only POST /api/worker/claim (empty JSON object); POST /api/worker/jobs/{uuid}/report (lease_token, envelope_hash, report). Worker report body is limited to 8192 bytes and claim body to 128 bytes. No network access from the worker container.

## Research and release gates

OWASP Transaction Authorization recommends server-side authorization, binding critical data and a final execution gate: https://cheatsheetseries.owasp.org/cheatsheets/Transaction_Authorization_Cheat_Sheet.html
SQLite isolation and immediate transactions: https://www.sqlite.org/isolation.html
OWASP REST Security: https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html (HTTPS and mutually authenticated clients before privileged remote services).

These sources guide the design; they do not certify it. Tests must cover separate roles including admin, historical actors, hash mismatch, duplicate claims, cancellation, rotation, expiry, report rejection, schema migration and actual loopback TCP/Docker execution on a disposable hosted CI runner. Standard Docker remains unsuitable for hostile AI-generated code. Evaluate gVisor or hardware-virtualized workers separately, add independently attested evidence, authenticated encrypted remote transport, per-job scoped credentials and resource accounting before real agent execution.

 v0.5.4 binds the existing fixed-plan-docker-v1 launcher to explicit runc selection. No job-envelope schema changes, no runsc selection from task data, no remote access or attestation. See [advanced isolation](ADVANCED_ISOLATION.md).
