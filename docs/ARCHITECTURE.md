# Architecture

v0.1 is intentionally a small modular monolith: browser -> FastAPI -> read-only bundled registry. Health describes the application only.

Target topology: authenticated web control plane -> persisted job queue -> isolated developer/reviewer workers -> scoped GitHub integration -> human-approved pull requests. A separate deployment identity receives approved artifacts. Production hosts must not run arbitrary PR code.

Planned PostgreSQL for state and audit records, Redis for jobs if needed, React/TypeScript for complex UI, separate provider adapters for models. These are proposed, not installed. Start with a simple dependency footprint and migrate when needed.

Trust boundaries: browser / API, control plane / execution sandbox, GitHub / deployment, public source / private runtime data. No cross-project credentials or employer telemetry. 
