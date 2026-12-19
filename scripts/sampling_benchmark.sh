#!/usr/bin/env bash
# Measure tail-sampling savings: same traffic with sampling OFF, then ON.
#   bash scripts/sampling_benchmark.sh [requests]      (default 200)
# Reads the collector's own counters (reset to 0 by each reload, so each run starts clean).
# Leaves sampling ON at the end.
set -euo pipefail
cd "$(dirname "$0")/.."
N=${1:-200}
C=$(docker compose ps -q otel-lgtm)

metric() {  # sum of a collector metric (optionally filtered by a label substring)
    docker exec "$C" curl -s localhost:8888/metrics |
        awk -v m="$1" -v f="${2:-}" '$1 ~ "^"m"([{]|$)" && index($1, f) { s += $NF } END { printf "%d", s }'
}

run() {  # sets globals in_<mode> / out_<mode>
    bash scripts/sampling.sh "$1" >/dev/null || { echo "toggle failed; aborting" >&2; exit 1; }
    uv run python demo/demo/traffic.py --requests "$N" --interval 0.02 >/dev/null
    uv run python scripts/smoke.py > "/tmp/smoke-$1.txt"
    sleep 25  # decision_wait 10s + batch + export
    local in out
    in=$(metric otelcol_receiver_accepted_spans 'transport="grpc"')
    out=$(metric otelcol_exporter_sent_spans 'otlp_http/traces')
    printf -v "in_$1" %d "$in"
    printf -v "out_$1" %d "$out"
}

run off
run on
printf '%-13s %12s %12s %8s\n' sampling spans_in spans_kept saved
printf '%-13s %12d %12d %7s%%\n' OFF "$in_off" "$out_off" "$(( 100 - 100 * out_off / in_off ))"
printf '%-13s %12d %12d %7s%%\n' ON "$in_on" "$out_on" "$(( 100 - 100 * out_on / in_on ))"
echo "Smoke trace IDs: /tmp/smoke-off.txt /tmp/smoke-on.txt"
docker exec "$C" curl -s localhost:8888/metrics | grep '^otelcol_processor_tail_sampling_count_traces_sampled.*sampled="true"' |
    sed -E 's/.*policy="([^"]+)".* ([0-9]+)$/  kept by \1: \2 traces/'
