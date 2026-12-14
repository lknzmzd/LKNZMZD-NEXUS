# v0.5.0 — Deterministic run-control foundation

This is a fixed local metadata checker, not an autonomous development agent, OS sandbox, code runner, or model integration. It accepts only the plan_check operation and a bounded task data structure; it performs no file access, shell commands, network calls, repository writes, model requests or credential retrieval. Task text is data, never executed. The check returns booleans and fixed notices, not a code review or test result.

Approve a task first, then request its run, approve the run separately, and explicitly start it. v0.5.1 adds authenticated roles and audit attribution; admin can approve both, so independent approval is not enforced. One run per task is permitted in this preview. A retry requires a new task. Cancellation is terminal; cancelling the parent cancels any active run atomically. Closing a task with an active run is rejected. Run approval never triggers execution automatically.

Schema v2 migrates the existing v1 SQLite database transactionally. Run state and event history survive restart. A running record has a deadline; the next successful run-control read detects expired records and marks them failed, never retries automatically. Conditional finalization prevents a cancelled or expired run from being marked successful. The fixed synchronous operation is bounded by validated input size and a 2048-byte output cap, with a maximum five-second elapsed-time accounting window. This is not a hard process kill or resource sandbox. No paid calls occur; zero model tokens and zero provider cost are used. Actual AI budgets and execution isolation remain unimplemented.

API: GET/POST /api/tasks/{uuid}/run; POST /api/tasks/{uuid}/run/transition (approve, start, cancel). Writes retain the local JSON/custom-header and origin protections. Keep the application loopback-only. See [local authentication](AUTH.md) for identity and permissions. No tamper-proof audit is provided. Back up the database while the app is stopped before upgrading; old v0.4 code rejects schema v2.

Before real AI/code execution: strengthen identity and enforce independent approvals, a separately isolated disposable worker with restricted filesystem/network and secrets, hard resource limits, independent validation, and narrowly scoped GitHub access. A successful deterministic check does not imply code correctness or permission to deploy.

 v0.5.2 introduces a separate Linux container prototype, not a replacement for the existing in-process run. See [sandbox](SANDBOX.md). No task approval automatically invokes Docker.

 v0.5.3 optionally supersedes a ready in-process run with a separately approved isolated fixed-check dispatch. The existing in-process checker remains unchanged; its admin approval is not independent. See [dispatch](DISPATCH.md).
