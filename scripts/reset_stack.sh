#!/usr/bin/env bash
# Wipe all stored telemetry (Tempo/Loki/Prometheus volumes) and restart the stack with fresh traffic.
#   bash scripts/reset_stack.sh
set -euo pipefail
cd "$(dirname "$0")/.."

read -r -p "This deletes ALL stored telemetry. Type yes to continue: " answer
[ "$answer" = "yes" ] || { echo "Aborted."; exit 1; }

docker compose down -v
docker compose up -d

wait_for() {  # name url timeout_seconds [required body regex]
    local deadline=$(( $(date +%s) + $3 )) pattern="${4:-}"
    echo -n "Waiting for $1"
    until body=$(curl -sf "$2") && { [ -z "$pattern" ] || grep -Eq "$pattern" <<<"$body"; }; do
        if [ "$(date +%s)" -ge "$deadline" ]; then
            echo; echo "ERROR: $1 not ready after $3s ($2). Check: docker compose logs" >&2
            exit 1
        fi
        echo -n "."; sleep 2
    done
    echo " ok"
}

wait_for "demo app" http://localhost:8000/health 120
wait_for "Grafana" http://localhost:3000/api/health 180 '"database"[[:space:]]*:[[:space:]]*"ok"'

uv run python demo/demo/traffic.py --requests 100 --interval 0.2

echo "Stack reset. Dashboards and alerts reload from provisioning; give it 2 minutes for panels to fill."
echo "Grafana state was reset: re-create the mcp-grafana service account token (see docs/mcp-grafana-setup.md) and update your MCP config."
