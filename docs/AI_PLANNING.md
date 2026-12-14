# v0.5.7 — Read-only AI planning

The first provider adapter uses OpenAI Responses at https://api.openai.com/v1/responses and the explicitly allowlisted gpt-6-luna model. No provider tool calls, browsing, file uploads, automatic repository fetching, commands, task mutations or automatic work. The provider may reject the model or schema for a particular account; live compatibility has not been tested. Official references: https://platform.openai.com/docs/api-reference/responses/create and https://platform.openai.com/docs/guides/structured-outputs . Provider storage is requested off (store=false); this is not a guarantee of zero provider retention. Review https://platform.openai.com/docs/guides/your-data and current pricing before use.

Native local application only. Default is disabled. Start from an interactive PowerShell terminal with the existing virtual environment active. Use a project-scoped API key with minimum required permissions; never paste it into chat, Git, screenshots or a browser form:

```powershell
$env:NEXUS_AI_PLANNING = "1"
$env:NEXUS_AI_MODEL = "gpt-6-luna"
$secret = Read-Host "OpenAI API key" -AsSecureString
$env:NEXUS_OPENAI_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
python -m uvicorn nexus.app:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Stop the process and remove NEXUS_OPENAI_API_KEY and NEXUS_AI_PLANNING environment variables when done. Do not expose NEXUS via LAN, proxy or tunnel. Docker Compose does not forward these variables by default. API usage is billed separately from ChatGPT.

Admin/operator selects a static approved public project and enters a non-sensitive question. Preview generates the exact JSON request, displays destination and digest, and stores only an actor-bound digest, ID and timestamps. No provider request happens at preview. Confirm the displayed payload and explicitly send; the server reconstructs it and rejects any mismatch, stale preview, duplicate send or wrong account. The same operator confirms their own planning request; no independent approval is implied. Static public registry labels are not live repository contents. Do not enter credentials, employer or private data. A small pattern filter catches common secrets, but is not comprehensive DLP; the operator must review the payload.

Limits: 2,000 question characters and 4,000 UTF-8 bytes; fixed schema and 1,500 requested output tokens; 64 KiB response bound, HTTP phase timeouts and 30-second async request deadline; five attempted requests per rolling 24 hours across accounts sharing the local database, one recent in-flight reservation, ten active previews per account, ten-minute preview expiry. Durable SQLite reservation happens before the network call. No automatic retry, including ambiguous timeout or cancellation. Attempts are counted even if rejected or provider usage is unknown. A crashed sending record is displayed as uncertain after 60 seconds; a later request is not proof the old provider call stopped. These are local request/token limits, not guaranteed billing limits; provider overhead, retention, actual charges, multiple databases and external usage are outside local control. Configure and monitor provider-side spending controls separately. No dollar estimate is fabricated. Store usage only if returned and validated. Metadata-only audit retains up to 10,000 rows, then refuses new previews; expired unsent previews are removed on preview. No raw question, model output or key stored in the ledger. Result displayed in the browser; lost on refresh. Browser textContent renders output as inert text, never HTML.

No schema migration to tasks/auth; separate planning.sqlite3 database in data. Back up while stopped. Deleting the ledger resets the local cap; filesystem operators are trusted. A local environment key is visible to privileged processes. The public registry and model content are untrusted. Strict output schema validation rejects unexpected tools, refusal, incomplete responses, incorrect types and oversized results; structured output is not proof of factual accuracy. Output is always labelled unverified, never connected to task approvals or execution.

CI uses httpx mock transport only; no real API calls, credits or secrets. Live provider integration and browser-level acceptance remain separate manual gates. No production deployment.

From v0.5.8 the operator may explicitly select up to three public repository files at one immutable commit. See [repository context](REPOSITORY_CONTEXT.md). No source files are persisted in the planning ledger.
