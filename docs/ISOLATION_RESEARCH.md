# Architecture decision: execution isolation (v0.5.2)

## Problem

The existing authenticated local API gates task/run transitions but performs only fixed data checks inside its own process. It does not provide hard resource enforcement or OS isolation. Earlier runs are not evidence of arbitrary code safety. Admin can self-approve; legacy approvals are unverified. Session cookies are intended for loopback HTTP. Keep the existing deployment off the public internet.

## Options investigated

| Candidate | Strength | Weakness | Decision |
|---|---|---|---|
| subprocess | portability | no security boundary | not suitable for untrusted code |
| hardened Docker | cgroups/namespaces, simple CI | shared kernel; daemon privilege | fixed trusted prototype only |
| rootless Docker | reduces daemon privilege | cgroup support must be verified | evaluate on dedicated worker host |
| gVisor | application kernel reduces host syscall exposure | workload compatibility, additional operations | preferred candidate to benchmark for generated code |
| Firecracker | hardware-virtualized microVMs | Linux/KVM, image and networking management | higher isolation candidate if host permits |
| GitHub-hosted runners | ephemeral VMs and CI integration | not a replacement for policy gateway or credential scoping | verification plane |

## Threat model and acceptance evidence

| Threat | Control in this prototype | Verification / residual risk |
|---|---|---|
| Prompt-injected shell command | fixed schema; no command interpreter | invalid fields rejected; hostile-looking text treated as data |
| Host file/credential access | narrow build contexts, no mounts, clean environment, no daemon socket in container | inspect config and runtime probes; trusted image required |
| Network exfiltration | network none | inspect and interface probe; no arbitrary code currently |
| Privilege escalation | nonroot, no capabilities, no-new-privileges, seccomp | runtime probes; shared kernel remains attack surface |
| CPU/RAM/process exhaustion | quota, memory/swap and PID caps | cgroup probes; actual OOMKilled status; no aggregate scheduling yet |
| Output flooding or hanging | bounded pipe reader, time accounting, forced removal | real output and timeout faults; daemon failure may leave orphan |
| Forged result | schema and expected result validation | not remote attestation; trusted image only |
| CI compromise | GitHub-hosted runner, contents read, no persisted checkout credentials | checkout/setup actions and worker base are digest/SHA-pinned; runner image and Python test dependencies remain mutable, and full provenance verification is deferred |
| Unauthorized production execution | no web-to-daemon connection, no production deployment | architecture review; dedicated worker not provisioned |
| Approval bypass | existing authenticated run API unchanged | standalone prototype deliberately not connected; independent approval gate required later |

## Sources reviewed

- Docker Engine security: https://docs.docker.com/engine/security/
- Rootless resource limits: https://docs.docker.com/engine/security/rootless/tips/
- Container run and resource controls: https://docs.docker.com/reference/cli/docker/container/run/ and https://docs.docker.com/engine/containers/resource_constraints/
- Network none: https://docs.docker.com/engine/network/drivers/none/
- Docker build context and reproducibility: https://docs.docker.com/build/concepts/context/ and https://docs.docker.com/build/building/reproducible-builds/
- gVisor security model: https://gvisor.dev/docs/architecture_guide/security/
- Firecracker production host setup: https://github.com/firecracker-microvm/firecracker/blob/main/docs/prod-host-setup.md
- GitHub Actions secure use: https://docs.github.com/en/actions/reference/security/secure-use
- OWASP agentic unexpected code execution: https://genai.owasp.org/agentic-applications-2026/asi05-unexpected-code-execution-rce/
- OWASP identity and privilege abuse: https://genai.owasp.org/agentic-applications-2026/asi03-identity-and-privilege-abuse/

## Release gates

Existing Windows/Linux unit/regression CI plus separate actual Docker CI must pass before merge. Document failures and limitations; no claiming safety based only on config or mocks. Subsequent work: independent authenticated approval and broker design; stronger runtime benchmark on disposable Linux infrastructure; immutable reviewed image provenance and policy; durable worker integration; real provider access with cost enforcement. Production deployment remains forbidden until separately verified.
