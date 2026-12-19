#!/usr/bin/env bash
# Toggle tail sampling on the traces pipeline, then hot-reload the collector.
#   bash scripts/sampling.sh on|off|status
set -euo pipefail
cd "$(dirname "$0")/.."
CFG=docker/otel-lgtm/otelcol-config.yaml
case "${1:-status}" in
  on)  procs="memory_limiter, transform/redact, tail_sampling, batch" ;;
  off) procs="memory_limiter, transform/redact, batch" ;;
  status) grep -q 'tail_sampling, batch\]  # SAMPLING' "$CFG" && echo on || echo off; exit 0 ;;
  *) echo "usage: $0 on|off|status" >&2; exit 2 ;;
esac
# Rewrite in place (same inode) so the single-file bind mount sees the change.
python3 - "$CFG" "$procs" <<'PY'
import re, sys
path, procs = sys.argv[1], sys.argv[2]
s = open(path).read()
s, n = re.subn(r"processors: \[[^\]]*\]  # SAMPLING", f"processors: [{procs}]  # SAMPLING", s)
assert n == 1, "SAMPLING marker not found"
open(path, "w").write(s)
PY
bash scripts/reload_collector.sh
echo "tail sampling: $1"
