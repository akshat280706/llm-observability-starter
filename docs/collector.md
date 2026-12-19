# OTel Collector (inside otel-lgtm)

- **Config:** `docker/otel-lgtm/otelcol-config.yaml`, bind-mounted as a **single file** to `/otel-lgtm/otelcol-config.yaml` (see `docker-compose.yml`).
- **Binary:** `otelcol-contrib` **v0.167.0**, pid 16, started by `/otel-lgtm/run-otelcol.sh` with `--config=file:./otelcol-config.yaml`. Its stdout/stderr go to `/dev/null` (`ENABLE_LOGS_OTELCOL` is unset), so use its metrics, not its logs.
- **Processors available:** transform, filter, tail_sampling, memory_limiter, batch, redaction, attributes, probabilistic_sampler (all checked with `otelcol-contrib components`).
- **Own metrics:** already scraped (`prometheus/collector` receiver → `127.0.0.1:8888`) into Prometheus as `otelcol_*`.

## Apply a config change without losing data

```bash
bash scripts/reload_collector.sh
```
It checks the container sees the same file as the host, runs `otelcol-contrib validate`, sends **SIGHUP** (in-place reload: same pid), then waits for `:13133/ready`.

- A reload **resets the collector's `otelcol_*` counters to 0**. Always use `rate()`/`increase()`.
- **Single-file bind mount gotcha:** anything that replaces the file instead of rewriting it (some editors, `git checkout`/`merge`) leaves the container on the **old** inode. The script detects this. Fix with `docker compose restart otel-lgtm`, which keeps the container's data (unlike `down`/`up` or `--force-recreate`).
- **This bit us once:** `git checkout`/`merge` swapped the file; `sampling.sh` then edited a file the container couldn't see. `docker compose restart otel-lgtm` fixed it, and old traces were still in Tempo afterwards (verified).
- **Never** `docker compose down`, `up --force-recreate otel-lgtm`, or `up --build` on otel-lgtm: the data lives in the container's writable layer.

## PII redaction (`transform/redact`, traces + logs pipelines)
- Strips query strings from `http.url`, `url.full`, `http.target`; deletes `url.query`.
- Applies the `T.redact` patterns (email, Indian phone, PAN case-insensitive, 12-digit ID) to **every string attribute** on spans, span events and log records, and to string log bodies. Patterns are rewritten for RE2 (no lookbehind, so `\b` instead), which makes them slightly less strict than the Python ones.
- This is the backup net. The app already strips query strings (`server_request_hook` in `instrument_app`) and redacts via `safe_attr` / `RedactingFilter`.
- Verified by sending raw PII straight to the collector (bypassing the app): span attribute, span event, `http.url` and log body all came out as `[EMAIL] [PHONE] [PAN] [ID]`, query stripped. `scripts/pii_audit.py` passes in all rows.

## Tail sampling (traces pipeline only)
`memory_limiter -> transform/redact -> tail_sampling -> batch`. Metrics and logs pipelines don't include it. `decision_wait: 10s`.
Keep if ANY: status ERROR · trace > 1500 ms · `llm.cost_usd` > 2.5e-5 · `llm.answer_grounded == false` · `rag.docs_returned == 0` · `rag.top_score < 0.05` · `mcp.tool_attempts >= 3`. Else 10% probabilistic.
Toggle: `bash scripts/sampling.sh off|on|status` (rewrites the `# SAMPLING` line in place and hot-reloads).
Thresholds and measurements: `docs/sampling-results.md`.
