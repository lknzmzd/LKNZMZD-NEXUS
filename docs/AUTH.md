# v0.5.1 — Local authentication

Run only on localhost. No default account and no browser registration. Stop NEXUS, back up data/tasks.sqlite3 and any existing auth database, then from the repository root with its Python environment active:

```sh
python -m nexus.auth set-user admin --role admin
```

Choose and confirm a unique password of at least 12 characters. Password entry is hidden in an interactive terminal. Never pass passwords as arguments, store them in Git, or share them in chat. Start NEXUS normally and sign in as admin. For Docker: start the loopback-only Compose service, then use an interactive terminal with `docker compose exec nexus python -m nexus.auth set-user admin --role admin`. Account state is in the existing data volume.

Roles: admin can perform all local task/run actions; operator creates plans, requests and starts fixed runs, cancels and closes; reviewer approves and cancels; viewer reads. All roles see all local tasks and monitoring. Provision additional accounts with the same CLI and explicit role. The CLI resets a password/role and revokes that account's sessions when the username exists. Use distinct accounts for approval separation; admin can self-approve, so this is not enforced independent review. The previous actor labels are not retroactively authenticated; old approvals are not suitable for real execution.

Passwords use PBKDF2-HMAC-SHA256 with individual random 32-byte salts and 600,000 iterations. Random session tokens are stored as hashes in auth.sqlite3; fixed eight-hour expiry, maximum five sessions per account, logout revocation, and password reset revocation. Login failures are globally throttled to five failed attempts per minute, persisted across process restarts. A local attacker could use this to deny login temporarily. No MFA, recovery email, account deletion, idle timeout or production identity provider. Cookie is HttpOnly and SameSite=Strict, intentionally not Secure for local HTTP; do not expose through a proxy, tunnel or LAN. No external API receives account credentials.

All project, metrics, agent, task and run APIs require login; application health and static login page are public locally. Writes retain JSON/custom header/origin checks. Role checks and actor attribution occur server-side. User account management requires local filesystem/terminal access, not an HTTP endpoint. The audit is not tamper-proof against local database access. SQLite task schema v3 adds run-event actor attribution, preserving legacy rows as unverified. Keep both database files private, back them up while stopped, and never sync them through Git. Each laptop has independent accounts and sessions.

Production deployment, TLS, stronger identity/revocation controls, independent approval enforcement, OS sandbox and real model execution remain deferred.

 v0.5.3 independent dispatch approval is stricter than the in-process checker. Distinct accounts and authenticated historical approvals are required even for admins. See [dispatch](DISPATCH.md).
