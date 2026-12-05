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

Whether a `docker exec` session inherits the same restriction is not guaranteed - it depends on your Docker/container runtime version and configuration, and some versions apply `no-new-privileges` to exec sessions too. Don't treat "manual `docker exec arp-scan` works, the plugin doesn't" as proof by itself; confirm directly instead:

```bash
# Main service process (PID 1)
docker exec netalertx cat /proc/1/status | grep NoNewPrivs

# The exec session itself
docker exec netalertx sh -c 'cat /proc/self/status | grep NoNewPrivs'
```

`1` means the restriction is active for that process; `0` means it isn't. If both report `1`, `no-new-privileges` is affecting exec sessions too on your setup, and the permission error has a different cause - re-check `cap_add` and [Missing capabilities](missing-capabilities.md) before assuming this page applies.

## How to Correct the Issue

Remove or change only the `no-new-privileges` entry in your docker-compose.yml - leave any other `security_opt` entries (a custom seccomp profile, AppArmor profile, etc.) in place:

```yaml
security_opt:
  - no-new-privileges:false   # change or remove just this entry
  - seccomp:unconfined        # keep other security_opt entries you rely on
```

Editing the compose file alone doesn't change an already-running container - recreate it for the new setting to take effect:

```bash
docker compose up -d
```

(`docker compose restart` is not enough - it reuses the existing container's configuration rather than picking up the compose file change.)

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
