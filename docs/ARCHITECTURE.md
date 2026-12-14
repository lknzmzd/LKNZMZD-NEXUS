# Architecture

v0.4 remains a small modular monolith: browser -> FastAPI -> read-only bundled registry, allowlisted public GitHub REST client and local runtime monitor. Health describes the application only. Local metrics are independent of GitHub and never connect to remote hosts. A local SQLite control plane persists task plans and transactional audit events. Approved plans do not execute. Trusted host and same-origin write checks mitigate browser attacks; full identity and authorization remain deferred.

Target topology: authenticated web control plane -> persisted job queue -> isolated developer/reviewer workers -> scoped GitHub integration -> human-approved pull requests. A separate deployment identity receives approved artifacts. Production hosts must not run arbitrary PR code.

Planned PostgreSQL for state and audit records, Redis for jobs if needed, React/TypeScript for complex UI, separate provider adapters for models. These are proposed, not installed. Start with a simple dependency footprint and migrate when needed.

Trust boundaries: browser / API, control plane / execution sandbox, GitHub / deployment, public source / private runtime data. No cross-project credentials or employer telemetry. 

 v0.5 adds an explicit, separately approved deterministic plan-check run with durable state and events in SQLite schema v2. The checker receives bounded data only; it is not an OS sandbox. Real provider calls, code execution and GitHub writes remain disabled.

 v0.5.1 adds local authenticated API access, CLI-managed accounts, revocable hashed-token sessions, role gates, and actor attribution. The local HTTP control plane is not production-ready.

 v0.5.2 adds a standalone trusted-worker prototype outside the web control plane. The launcher is intentionally absent from the app Docker build and does not receive API requests, credentials or task database access. See docs/SANDBOX.md and docs/ISOLATION_RESEARCH.md. Generated-code execution remains blocked.

 v0.5.3 adds a disabled-by-default local dispatch queue and standalone worker client; the web process has no Docker socket or launcher. Independent account approval binds a versioned immutable envelope. One-time leases and report validation are transactional in SQLite schema v4. Reports are not attestation. See docs/DISPATCH.md.
