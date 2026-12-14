# v0.5.2 — Disposable trusted-worker prototype

## Boundary and use

The v0.5.2 standalone launcher does not run inside the web application. v0.5.3 adds an optional separately invoked local client and broker; see [dispatch](DISPATCH.md). The existing deterministic run path remains unchanged. The application has no Docker socket, shell endpoint, provider credential or remote execution access. Do not mount the Docker socket into the web application. Only a trusted local operator on a disposable Linux worker/CI VM may launch this prototype. Docker daemon access is highly privileged. Do not run this on a production server or a work laptop containing employer data.

The worker accepts a strictly validated bounded plan object over stdin and emits only fixed metadata booleans and runtime boundary probes. No source code checkout, arbitrary command, model request, repository write, user-controlled image, filesystem mount, or provider credential is supplied by the control plane. The CLI image ID is selected by the trusted local operator; it must be a reviewed local image, not one supplied by task text. The launcher checks an immutable image ID, not an image signature or provenance attestation.

## Controls

- Dedicated minimal build contexts exclude repository files and runtime databases. Worker image has only the fixed checker added to a Python base. The base digest observed in the initial successful CI run is pinned in sandbox/base-image.txt. CI pulls that digest and uses the resulting immutable local image ID. Base updates require explicit review; this alone is not a reproducible build or signed provenance. No package installation inside worker image.
- Linux/cgroup v2 required. Non-root UID/GID 10001, all capabilities dropped, no-new-privileges, default seccomp filter, no network except loopback, read-only root filesystem, no host mounts, no Docker socket, no published ports, private cgroup namespace and no IPC sharing.
- 0.5 CPU quota, 64 MiB memory, no additional swap, 32 PIDs, 64 file descriptors, no core dumps. Inspect configured policy before start; worker verifies effective cgroup/namespace settings and fails closed if a probe is missing or false. No claims of host-wide resource isolation.
- Fixed bounded input (20,000 bytes), output (4,096 bytes), no task text in process arguments or evidence, clean Docker client environment, explicit local Unix socket, no remote DOCKER_HOST, no automatic pull at execution. The worker does not receive the host environment.
- Timeout 1–30 seconds (default 10), further capped by the plan's max_seconds, applies to attached execution, not Docker startup/inspection/cleanup. Output overflow or timeout kills the client and force-removes the named container. Verify absence after removal; uncertain cleanup fails closed. Daemon outage or a timed-out create can leave an orphan; dedicated CI checks for and removes labelled leftovers and fails the job. No claim of guaranteed cleanup under daemon failure.
- CI tests intentionally induce timeout, output overflow and out-of-memory termination (confirmed using Docker State.OOMKilled and exit code 137) with a **separate fault-injection image**. Never use that image as an actual worker. No paid calls, no AI tokens.

## Run on a disposable Linux test VM only

Python 3.12, Docker Engine with cgroup v2 and enforced resource limits, access to a local Docker socket. No NEXUS server credentials or private repositories on the VM. Rootless Docker is a future deployment evaluation, not a verified requirement on the current runner.

```sh
base=$(cat sandbox/base-image.txt)
docker pull "$base"
docker build --network=none --build-arg "BASE_IMAGE=$base" --iidfile /tmp/nexus-worker-id sandbox
printf '%s' '{"title":"Verify plan","description":"Example","max_tokens":100,"max_seconds":30,"max_cost_cents":0}' | python -m sandbox.launcher --image-id "$(cat /tmp/nexus-worker-id)" --acknowledge-disposable-host
```

A passing report requires the exact result schema, all worker probes true, configured policy match, and verified container absence. This evidence is not a cryptographic attestation; a malicious image could fabricate its own probes. Only reviewed images are in scope. Windows unit tests cover protocol and policy; real container validation is Linux-only.

## Unresolved gates

Standard Docker shares the host kernel. It is not approved for hostile AI-generated code. v0.5.3 adds authenticated local dispatch and separate-account approval with durable leases. No independently attested evidence, encrypted remote gateway, per-job scoped GitHub credential, artifact signing or hard aggregate job budget exists yet. The local web app's v0.5.0 deterministic checker is still in-process; this prototype does not replace it or update the task DB. The standalone CLI report is not an authenticated task result. Before connecting any code-writing model, evaluate gVisor/Firecracker or disposable isolated VM, and test the actual worker host. Never treat a successful prototype test as production acceptance.

See [isolation decision and threat model](ISOLATION_RESEARCH.md).

 v0.5.4 explicitly selects runc for existing dispatch and inspects runtime identity; runsc is restricted to standalone feasibility experiments. See [advanced isolation](ADVANCED_ISOLATION.md).
