# LKNZMZD NEXUS

Self-hosted AI engineering and infrastructure intelligence platform.

## v0.2.0 — GitHub Intelligence (development preview)

Read-only command centre with live application health, an approved public repository registry and GitHub REST snapshots: recent commits, issues, pull requests, default-branch CI runs and releases. No AI execution, remote server monitoring, authentication or production deployment is implemented yet.

### Run locally

Requires Python 3.12.

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
python -m uvicorn nexus.app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. API: /api/health, /api/projects and /api/github/{owner}/{repository}.

GitHub snapshots work without credentials. See [GitHub configuration and limitations](docs/GITHUB.md) for caching, preview bounds and optional read-only token configuration.

### Docker (optional)
```sh
docker compose up --build -d
docker compose logs -f
```

Docker binds to loopback only. Do not expose this development preview to the internet. Use a separate deployment with authentication, TLS, backups and resource limits before production.

### Development
GitHub is the source of truth. See [roadmap](docs/ROADMAP.md), [architecture](docs/ARCHITECTURE.md), [security policy](SECURITY.md) and [agent instructions](AGENTS.md). CI must pass before merging subsequent changes. No secrets, employer data or production credentials belong in this public repository.
