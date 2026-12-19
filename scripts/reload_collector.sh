#!/usr/bin/env bash
# Apply docker/otel-lgtm/otelcol-config.yaml to the running collector WITHOUT recreating
# the otel-lgtm container (recreating wipes Tempo/Loki/Prometheus data and Grafana state).
#   bash scripts/reload_collector.sh
set -euo pipefail
cd "$(dirname "$0")/.."
C=$(docker compose ps -q otel-lgtm)
CFG=docker/otel-lgtm/otelcol-config.yaml

# 1. The file is a single-file bind mount. If an editor or git replaced the file (new
#    inode), the container still sees the OLD content. Detect that instead of silently
#    reloading stale config.
if [ "$(docker exec "$C" sha256sum /otel-lgtm/otelcol-config.yaml | cut -d" " -f1)" != "$(sha256sum "$CFG" | cut -d" " -f1)" ]; then
    echo "ERROR: container sees a different $CFG (bind mount points at the old inode)." >&2
    echo "Fix: 'docker compose restart otel-lgtm' (keeps data; NOT down/up), then rerun." >&2
    exit 1
fi

# 2. Validate first: a bad config on reload makes the collector exit.
docker exec "$C" bash -c 'cd /otel-lgtm && ./otelcol-contrib/otelcol-contrib validate \
    --feature-gates service.profilesSupport --config=file:./otelcol-config.yaml'

# 3. SIGHUP = in-place reload (same process, internal counters reset to 0).
PID=$(docker exec "$C" bash -c 'for p in /proc/[0-9]*; do tr "\0" " " < $p/cmdline 2>/dev/null | grep -q "^./otelcol-contrib/otelcol-contrib" && echo ${p#/proc/}; done; true' | head -1)
docker exec "$C" bash -c "kill -HUP $PID"
sleep 3
docker exec "$C" bash -c "test -d /proc/$PID" || { echo "ERROR: collector exited after reload" >&2; exit 1; }
for _ in $(seq 15); do
    docker exec "$C" curl -sf localhost:13133/ready >/dev/null && { echo "Collector reloaded (pid $PID)."; exit 0; }
    sleep 1
done
echo "ERROR: collector not ready after reload" >&2; exit 1
