#!/usr/bin/env bash
# Wipe all stored telemetry (Tempo/Loki/Prometheus volumes) and restart the stack with fresh traffic.
#   bash scripts/reset_stack.sh
set -euo pipefail
cd "$(dirname "$0")/.."

read -r -p "This deletes ALL stored telemetry. Type yes to continue: " answer
[ "$answer" = "yes" ] || { echo "Aborted."; exit 1; }

docker compose down -v
docker compose up -d

wait_for() {  # name url timeout_seconds
    local deadline=$(( $(date +%s) + $3 ))
    echo -n "Waiting for $1"
    until curl -sf "$2" >/dev/null; do
        if [ "$(date +%s)" -ge "$deadline" ]; then
            echo; echo "ERROR: $1 not ready after $3s ($2). Check: docker compose logs" >&2
            exit 1
        fi
        echo -n "."; sleep 2
    done
    echo " ok"
}

wait_for "demo app" http://localhost:8000/health 120
# ponytail: curl -f only checks HTTP 200; Grafana returns 200 with "database": "ok" when healthy.
wait_for "Grafana" http://localhost:3000/api/health 180

uv run python demo/demo/traffic.py --requests 100 --interval 0.2

echo "Stack reset. Dashboards and alerts reload from provisioning; give it 2 minutes for panels to fill."
