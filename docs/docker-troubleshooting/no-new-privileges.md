# no-new-privileges Blocking Capabilities

## Issue Description

ARPSCAN, NMAP, or other network-scanning plugins fail with a permission error such as:

```
pcap_activate: eth0: You don't have permission to perform this capture on that device
(Attempt to create packet socket failed - CAP_NET_RAW may be required)
```

even though `cap_add: [NET_RAW, NET_ADMIN]` (or equivalent) is correctly set, and running the exact same command manually via `docker exec` succeeds and finds devices.

## Why You're Seeing This Issue

The container has a `security_opt: - no-new-privileges:true` entry (directly in your own compose file, or inherited from a host/orchestrator default - some NAS Docker UIs and hardened Kubernetes/Portainer presets enable this automatically).

`no-new-privileges` is a kernel-level flag applied to the container's entrypoint process (PID 1) and inherited by every process it forks or execs from then on - the long-running `python3 -m server` process and every scan plugin it spawns as a subprocess. Once set, the kernel refuses to grant *any* privilege gain on exec to that whole process tree, which blocks both ways NetAlertX's scanners can gain capabilities:

- **File capabilities** - the image sets `+eip` capabilities directly on `arp-scan`, `nmap`, `nbtscan`, and similar binaries (see [Missing capabilities](missing-capabilities.md)). `no-new-privileges` blocks a setcap'd binary from actually using those capabilities on exec.
- **setuid escalation** - a workaround like setting `ARPSCAN_ARGS` to prefix the command with `sudo` is blocked the same way, since `sudo`'s own privilege escalation is also an exec-time privilege gain.

A fresh `docker exec` session is **not** a fork/exec descendant of PID 1 - it's a separate process the container runtime attaches directly - so it isn't subject to the same flag. This is exactly why manual testing (`docker exec netalertx arp-scan ...`, even as a non-root user) succeeds while the plugin running inside the actual service process fails with the identical command.

## How to Correct the Issue

Remove the restriction from your docker-compose.yml:

```yaml
security_opt:
  - no-new-privileges:false   # or just remove the security_opt block entirely
```

If your orchestrator or NAS UI enforces `no-new-privileges` at the host level and you can't override it per-container, the only reliable workaround is to bypass the capability mechanism entirely by running as root:

```yaml
environment:
  - PUID=0
  - PGID=0
```

Root already has every capability granted to the container regardless of `no-new-privileges`, so this sidesteps the issue - see [Running as root](running-as-root.md) for the security tradeoffs of that choice.

## Additional Resources

Docker Compose setup can be complex. We recommend starting with the default docker-compose.yml as a base and modifying it incrementally.

For detailed Docker Compose configuration guidance, see: [DOCKER_COMPOSE.md](https://docs.netalertx.com/DOCKER_COMPOSE)
