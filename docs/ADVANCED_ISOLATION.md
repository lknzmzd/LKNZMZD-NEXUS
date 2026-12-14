# v0.5.4 — Advanced isolation feasibility

## Decision and scope

Continue to allow only the fixed trusted metadata workload. Explicitly select runc for the existing dispatch path. runsc is available only through the separate trusted feasibility harness, not a task, API or model input. The Docker runtime must be registered and exactly match HostConfig.Runtime after creation; absent, malformed or mismatched runtime information fails closed. Never substitute runc for a requested runsc test. These are configuration checks, not cryptographic proof of the runtime binary or effective isolation.

gVisor places a userspace application kernel between the workload and host Linux kernel. Systrap is a practical candidate for disposable hosted Linux VMs because it does not depend on nested KVM. Its emulated /proc and cgroups may differ from runc; the current fixed check requires all existing probes without relaxation. A failed probe is an incompatibility, not an isolation success. The experimental CI workflow attempts a version-pinned install from the upstream signed apt archive on an ephemeral GitHub-hosted runner, logs its outcome, and evaluates the actual registered runtimes. The upstream archive signing key is obtained over HTTPS at run time, not independently pinned; this remains a supply-chain limitation. No production host installation. The regular regression workflow does not install gVisor.

Firecracker requires Linux KVM, a guest kernel and root filesystem, separate jailer configuration and resource/network management. The harness checks whether /dev/kvm supports KVM API version 12; this is only a prerequisite, not a boot or isolation test. Nested virtualization on hosted runners is not officially supported. Do not provision a persistent self-hosted runner on a production server.

## Benchmark semantics

Three sequential samples per runtime use the same immutable trusted worker image, identical plan, resource settings and limits. Measure the full create, inspect, execute and cleanup cycle using a monotonic clock. Output lists individual samples and median only when all three pass. No invented measurements for unavailable runtimes. A verified failure is incompatible, missing runtime unavailable, uncertain cleanup blocked. An uncertain cleanup stops further samples; CI independently checks labelled leftovers. A failed or unavailable candidate does not authorize generated code, remote operation or production use. These measurements do not represent arbitrary code throughput, CPU overhead, memory overhead or production latency. Evaluate representative build workloads only after a stronger boundary is separately approved.

## Worker identity and evidence design

Existing dispatch hashes the envelope and binds a one-time lease to a separate local bearer key. This prevents replay across jobs but not fabricated observations by a malicious credential holder. Runtime registry data and in-container probes are not attestation.

Future remote protocol: mutually authenticated TLS with short-lived per-worker certificates, explicit identity-to-capability policy, revocation and rotation; separate scheduler and observer identities. Bind an observer-signed record to the exact job hash, single-use lease nonce, immutable image and runtime provenance, host identity, timestamp, termination state and cleanup observations. Validate freshness and replay in a durable transaction. A signature only proves who signed a statement, not that it is true; independent trusted host observation or verified hardware attestation is still required. No signing keys, certificates, remote listener, attestation verifier or generated-code execution are implemented in v0.5.4. No relaxation of existing dispatch checks.

## References

- gVisor security architecture: https://gvisor.dev/docs/architecture_guide/intro/
- Platforms and nested VM tradeoffs: https://gvisor.dev/docs/architecture_guide/platforms/
- Installation and release selection: https://gvisor.dev/docs/user_guide/install/
- Production guidance: https://gvisor.dev/docs/user_guide/production/
- Performance guidance: https://gvisor.dev/docs/architecture_guide/performance/
- Firecracker requirements and jailer: https://github.com/firecracker-microvm/firecracker/blob/main/docs/getting-started.md and https://github.com/firecracker-microvm/firecracker/blob/main/docs/prod-host-setup.md
- Hosted runner restrictions: https://docs.github.com/en/actions/concepts/runners/github-hosted-runners

Remaining gates: demonstrate compatible candidate runtime and effective enforcement on a dedicated worker host, validate representative workloads and host-level resource accounting, independent evidence and encrypted transport, scoped credentials, provider cost limits, no automatic fallback. A passing feasibility workflow never grants permission to run generated code.
