# LKNZMZD NEXUS

Self-hosted AI engineering and infrastructure intelligence platform.

## v0.7.0 — Persistent Engineering Memory (development preview)

Local command centre with live application health, an approved public repository registry and GitHub REST snapshots: recent commits, issues, pull requests, default-branch CI runs and releases. Local read-only CPU, memory, storage, uptime and process monitoring is now available. Persistent local task planning, approvals and audit events are available. Separate run requests, approvals, cancellation and a fixed metadata checker are available. Local login, revocable sessions and role-based task permissions are available. Optional authenticated read-only AI planning is disabled by default. No AI-powered code execution, remote server monitoring or production deployment is implemented.

### Run locally

Requires Python 3.12.

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
# First run only: create a local account (interactive password prompt)
python -m nexus.auth set-user admin --role admin
python -m uvicorn nexus.app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. API: /api/health, /api/projects, /api/github/{owner}/{repository} and /api/server/metrics.

GitHub snapshots work without credentials. See [GitHub configuration and limitations](docs/GITHUB.md) for caching, preview bounds and optional read-only token configuration.

See [local monitoring](docs/MONITORING.md) for native vs container scope and limitations.

See [task orchestration](docs/TASKS.md) for the local SQLite store, approval workflow, budget limits and security boundaries.

See [run control](docs/RUNS.md) for the execution boundary, schema migration and remaining prerequisites.

See [local authentication](docs/AUTH.md) for role permissions, account setup, session security and database migration. Back up existing data before upgrade.

A disabled-by-default local worker queue supports independent account approval, immutable job digests and one-time leases. A trusted Linux worker can be invoked separately on a disposable VM. See [dispatch](docs/DISPATCH.md), [sandbox](docs/SANDBOX.md) and [research](docs/ISOLATION_RESEARCH.md). No Docker socket in the web service.

### Docker (optional)
```sh
docker compose up --build -d
# First run only: provision the local account
docker compose exec nexus python -m nexus.auth set-user admin --role admin
docker compose logs -f
```

Docker binds to loopback only. Do not expose this development preview to the internet. Use a separate deployment with authentication, TLS, backups and resource limits before production.

### Development
GitHub is the source of truth. See [roadmap](docs/ROADMAP.md), [architecture](docs/ARCHITECTURE.md), [security policy](SECURITY.md) and [agent instructions](AGENTS.md). CI must pass before merging subsequent changes. No secrets, employer data or production credentials belong in this public repository.

Advanced runtime experiments remain standalone and do not authorize generated code. See [advanced isolation](docs/ADVANCED_ISOLATION.md).

See [host observation](docs/HOST_EVIDENCE.md) for standalone diagnostics and trust limitations.

See [resource enforcement experiments](docs/RESOURCE_ENFORCEMENT.md) for trusted CI-only fault tests.

See [AI planning](docs/AI_PLANNING.md) for explicit provider configuration, privacy and request limits.

Optional commit-pinned public file context for AI planning: [repository context](docs/REPOSITORY_CONTEXT.md).

See [engineering review](docs/ENGINEERING_REVIEW.md) for checked source references and manual task drafts.

See [independent review](docs/INDEPENDENT_REVIEW.md) for retention, separate account decisions and browser acceptance.

See [AI critique](docs/AI_CRITIQUE.md) for the separately enabled second-pass workflow.

See [release reliability and provider acceptance](docs/RELEASE_RELIABILITY.md).

See [engineering synthesis](docs/SYNTHESIS.md) for deterministic evidence comparison and human notes.

See [project memory](docs/PROJECT_MEMORY.md) for curated local records, provenance, search and retention.
