# Local runtime monitoring — v0.3.0

GET /api/server/metrics samples only the environment running NEXUS. No network host discovery, remote access, shell commands, Docker socket or privileged mounts are used. The existing loopback-only launch is required; the API requires local login since v0.5.1.

Native Windows/Linux/macOS: psutil reports OS-visible CPU (100 ms sample), memory (total minus available), filesystem containing the application, system uptime and NEXUS process RSS/uptime. Virtual machines and other restricted environments may expose virtualized rather than physical resources. No hostname, username, process listing, serial number or IP is collected.

Docker Compose explicitly sets NEXUS_RUNTIME=container. Common container markers are detected as a fallback; other runtimes should set the variable explicitly. Containers use the visible cgroup v2 root's cpu.stat and memory.current/memory.max when readable. CPU is percentage of one core over consecutive samples, not percentage of a quota; it can exceed 100%. The first sample has no CPU delta. Unlimited memory has no finite denominator. Missing/unsupported cgroups show unavailable, never substitute host CPU or RAM. The storage metric is the visible application filesystem, not the physical disk. System uptime is deliberately unavailable in containers.

NEXUS_ROLE=deployment is an optional local label, not evidence that a remote server is connected. Default is development. Both laptops monitor themselves independently. Snapshots are cached for five seconds per process, with a lock around sampling. Each metric has its own availability state and the snapshot has a UTC timestamp. Browser polling runs every six seconds while visible, independent of GitHub refresh. No history is persisted.

Install dependencies and restart NEXUS after upgrading. Windows CI and Linux CI run mocked metric tests and API smoke tests. Actual host values and Docker cgroup behavior depend on the machine and need local validation. Do not expose this development application publicly or deploy to a production host until authentication and deployment are separately approved.
