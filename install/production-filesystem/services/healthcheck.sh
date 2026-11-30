#!/bin/bash

# NetAlertX Comprehensive Health Check Script
# This script verifies all critical services and endpoints are functioning

set -e

# HEALTHCHECK always execs as the image's configured USER (root - see
# Dockerfile's final `USER "0"`), never as the PUID:PGID that root-entrypoint.sh
# drops the rest of the container's process tree to. Runtime paths like
# ${NETALERTX_API} end up chmod 700, owned by PUID:PGID, so under the
# documented minimum production capability set (cap_drop: ALL plus only
# SETUID/SETGID/NET_*/CHOWN - no DAC_OVERRIDE) root can't traverse into them
# and the checks below would wrongly report files as missing. Re-exec as that
# same PUID:PGID instead of requesting the broader DAC_OVERRIDE capability -
# matches how root-entrypoint.sh already drops privilege for every other
# process in the container, so pgrep/port checks below are unaffected.
if [ "$(id -u)" -eq 0 ]; then
    HC_PUID="${PUID:-${NETALERTX_UID:-20211}}"
    HC_PGID="${PGID:-${NETALERTX_GID:-20211}}"
    # PUID=0 means the whole container (including /tmp/api's ownership) is
    # already root - no identity switch needed, and skipping it avoids an
    # unnecessary dependency on su-exec working for a case where it's a no-op.
    #
    # `su-exec ... true` is a cheap dry run proving the switch actually works
    # before committing to the real `exec`: once `exec` launches su-exec, bash
    # has handed the process over - if su-exec then fails internally (e.g.
    # SETUID/SETGID unexpectedly missing at runtime), the script doesn't get
    # a chance to fall back, and every check below (and its diagnostic output)
    # is lost to su-exec's own raw error instead. Falling through here (no
    # loop in this script) runs the checks directly as root exactly once -
    # there's nothing to retry.
    if [ "${HC_PUID}" -ne 0 ] && command -v su-exec > /dev/null 2>&1 \
       && su-exec "${HC_PUID}:${HC_PGID}" true 2>/dev/null; then
        exec su-exec "${HC_PUID}:${HC_PGID}" "$0" "$@"
    fi
fi

EXIT_CODE=0

echo "[HEALTHCHECK] Starting comprehensive health check..."

# Function to log errors and set exit code
log_error() {
    echo "[HEALTHCHECK] ERROR: $1" >&2
    EXIT_CODE=1
}

# Function to log success
log_success() {
    echo "[HEALTHCHECK] ✓ $1"
}

# 1. Check if crond is running
if pgrep -f "supercronic" > /dev/null; then
    log_success "supercronic is running"
else
    log_error "supercronic is not running"
fi

# 2. Check if php-fpm is running
if pgrep -f "php-fpm" > /dev/null; then
    log_success "php-fpm is running"
else
    log_error "php-fpm is not running"
fi

# 3. Check if nginx is running
if pgrep -f "nginx" > /dev/null; then
    log_success "nginx is running"
else
    log_error "nginx is not running"
fi

# 4. Check if python /app/server is running
if pgrep -f "python.*server" > /dev/null; then
    log_success "python /app/server is running"
else
    log_error "python /app/server is not running"
fi

# 5. Check port 20211 is open
CHECK_ADDR="${LISTEN_ADDR:-127.0.0.1}"
[ "${CHECK_ADDR}" == "0.0.0.0" ] && CHECK_ADDR="127.0.0.1"
if timeout 10 bash -c "</dev/tcp/${CHECK_ADDR}/${PORT:-20211}" 2>/dev/null; then
    log_success "Port ${PORT:-20211} is responding"
else
    log_error "Port ${PORT:-20211} is not responding"
fi

# NOTE: GRAPHQL_PORT might not be set and is initailized as a setting with a default value in the container. It can also be initialized via APP_CONF_OVERRIDE
# # 6. Check port 20212/graphql returns "graphql" in first lines
# GRAPHQL_PORT=${GRAPHQL_PORT:-20212}
# if curl -sf --max-time 10 "http://localhost:${GRAPHQL_PORT}/graphql" | head -10 | grep -i "graphql" > /dev/null; then
#     log_success "Port ${GRAPHQL_PORT}/graphql is responding with GraphQL content"
# else
#     log_error "Port ${GRAPHQL_PORT}/graphql is not responding or doesn't contain 'graphql'"
# fi

# 6. Check app_state.json isn't stale (backend main loop may be hung/dead).
# Independent of checks 1-5: the python process and port can stay up while
# the main loop's own thread is dead or stuck - see the mtime rationale in
# server/app_state.py (lastUpdated only moves when a real state change is
# written, which happens on nearly every loop iteration).
#
# APP_STATE_STALE_THRESHOLD_SEC must exceed the longest legitimate interval
# between actual app_state.json writes - not just your slowest plugin's
# RUN_TIMEOUT in isolation (that's the single largest known contributor, but
# not the only one). Scanner plugins on large subnets are commonly configured
# well above the 600s default; raise this value to match.
API_ROOT="${NETALERTX_API:-${NETALERTX_TMP:-/tmp}/api}"
STATE_FILE="${API_ROOT%/}/app_state.json"
STALE_THRESHOLD_SEC="${APP_STATE_STALE_THRESHOLD_SEC:-600}"

if [ -f "$STATE_FILE" ]; then
    now_epoch=$(date +%s)
    mtime_epoch=$(stat -c %Y "$STATE_FILE" 2>/dev/null || stat -f %m "$STATE_FILE" 2>/dev/null || echo "")
    if [ -z "$mtime_epoch" ]; then
        log_error "Could not read mtime for $STATE_FILE (race: deleted between the -f check and stat?)"
    else
        age=$(( now_epoch - mtime_epoch ))
        if [ "$age" -gt "$STALE_THRESHOLD_SEC" ]; then
            log_error "app_state.json hasn't updated in ${age}s (threshold ${STALE_THRESHOLD_SEC}s) - backend loop may be hung"
        else
            log_success "app_state.json updated ${age}s ago"
        fi
    fi
else
    log_error "app_state.json not found at $STATE_FILE"
fi

# Summary
if [ $EXIT_CODE -eq 0 ]; then
    echo "[HEALTHCHECK] ✅ All health checks passed"
else
    echo "[HEALTHCHECK] ❌ One or more health checks failed"
fi

exit $EXIT_CODE
