## What we built

Track 4: Observability for AI. We instrumented the customer-support demo app (`/ask`, `/rag`, `/agent`, MCP tools) and wired it into the `grafana/otel-lgtm` stack. Status below is as of the final integration on `main`; anything not done is listed under [Not finished](#not-finished-honest-list).

### Flow

```mermaid
flowchart LR
    A["FastAPI Support AI<br/>/ask · /rag · /agent · MCP"] --> B["OpenTelemetry + llm_obs SDK"]
    B --> C["OTLP<br/>4317 / 4318"]
    C --> D["Grafana OTel LGTM<br/>(collector: redact + tail sampling)"]
    D --> E["Grafana<br/>Dashboards and Exploration"]
    F["Developers"] --> E
```

### Deliverable 1: Cross-boundary OTel instrumentation and PII guardrails

- **What we did:** One span per stage (`rag.retrieve`, `prompt.build`, `chat <model>`, `execute_tool <tool>`) so a `/rag` or `/agent` request renders as one Tempo waterfall, including the MCP server's own span. Spans use `gen_ai.*` plus `llm.*`, `rag.*`, `mcp.*` attributes (cost, prompt version, retrieval score, tool attempts). PII is redacted in three places: `safe_attr` for spans, `RedactingFilter` for logs, and a collector `transform/redact` net that also strips URL query strings.
- **Files:** `demo/demo/server.py` (stage functions), `sdk/llm_obs/telemetry.py` (`redact`, `safe_attr`, `RedactingFilter`, `instrument_app`), `docker/otel-lgtm/otelcol-config.yaml` (`transform/redact`), `scripts/pii_audit.py`.
- **How to verify:** `uv run python scripts/smoke.py`, then paste a printed trace ID into Grafana -> Explore -> Tempo. Run `uv run python scripts/pii_audit.py` (greps Tempo and Loki for raw email, phone, PAN, ID; expect all rows `pass`).

### Deliverable 2: Bounded-cardinality metrics and exemplars

- **What we did:** A metrics module with explicit histogram views and a fixed label allow-list (no `prompt`, `user_id` or `trace_id` labels), wired into every stage of `server.py`. Exported names in Prometheus: `llm_requests_total`, `llm_request_duration_seconds_*`, `rag_retrieval_duration_seconds_*`, `llm_ttft_seconds_*`, `llm_tokens_total`, `llm_cost_usd_USD_total` (note the `_USD_` unit suffix), `llm_quality_failures_total`, `mcp_tool_attempts_*`. Histogram recordings carry exemplars (trace IDs) that link to Tempo.
- **Files:** `demo/demo/metrics.py`, `demo/demo/test_metrics.py`, `sdk/llm_obs/telemetry.py` (`labels()`), `dashboards/json/llm-support.json`.
- **How to verify:** `uv run pytest`; open the dashboard at http://localhost:3000/d/llm-support. The p95/p99 latency panel shows exemplar dots. Dots on healthy requests may 404 in Tempo because tail sampling drops 90% of healthy traces; slow/error dots resolve.

### Deliverable 3: Quality-aware tail sampling

- **What we did:** Collector pipeline `memory_limiter -> transform/redact -> tail_sampling -> batch`, `decision_wait: 10s`. Keep a trace if ANY of: status ERROR, duration > 1500 ms, `llm.cost_usd` > 2.5e-5, `llm.answer_grounded == false`, `rag.docs_returned == 0`, `rag.top_score < 0.05`, `mcp.tool_attempts >= 3`. Otherwise 10% probabilistic. Applies to traces only. **Benchmark: 84% of spans saved** (2493 -> 399 spans, same workload with sampling off vs on), and every trace matching a keep rule was kept (see `docs/sampling-results.md`).
- **Files:** `docker/otel-lgtm/otelcol-config.yaml`, `scripts/sampling.sh`, `scripts/reload_collector.sh`, `scripts/sampling_benchmark.sh`, `docs/collector.md`, `docs/sampling-results.md`.
- **How to verify:** `bash scripts/sampling.sh status`; re-run the benchmark with `bash scripts/sampling_benchmark.sh 200`; the dashboard's "Tail sampling savings" row shows spans received vs kept live. Apply config edits with `bash scripts/reload_collector.sh`.

### Deliverable 4: Silent failure and drift detection, Grafana alerting

- **What we did:** A quality inspector runs on every final answer and sets `llm.answer_grounded` / `llm.quality_reason` with one of `empty_answer`, `no_docs`, `low_retrieval` (top score < 0.05), `ungrounded` (word overlap < 0.20), and counts `llm_quality_failures_total`. On healthy traffic (126 requests, no chaos) it flagged **0%**. Two provisioned Grafana alert rules, each with a noise guard and `for: 2m`, plus Tempo/Loki links in the annotations:
  - **Silent failures:** quality-failure share > 5% over 5m (guard: at least 20 successful requests in 5m).
  - **MCP retry loop:** any request with >= 3 tool attempts in 5m (guard: at least 5 agent requests in 5m).
- **Files:** `demo/demo/quality.py`, `dashboards/provisioning/alerting/llm-alerts.yaml`, `dashboards/json/llm-support.json`, `docs/fault-map.md`, `docs/demo-runbook.md`.
- **How to verify:** Grafana -> Alerting -> Alert rules shows both rules. Turn on `silent_bad` or `mcp_retry_loop` with traffic running; both rules went pending, then firing within ~3 minutes in testing.

### Deliverable 5: Grafana MCP and live mystery fault demo

- **What we did:** A triage runbook: what to look at in the first 30 seconds, then per-fault symptom, drill-down, TraceQL, LogQL, a prompt for `mcp-grafana`, and the one-line root cause. `scripts/reset_stack.sh` reminds you to re-create the `mcp-grafana` service-account token after a Grafana reset.
- **Files:** `docs/demo-runbook.md`, `docs/mcp-grafana-setup.md`, `scripts/reset_stack.sh`.
- **How to verify:** Fire a fault (`curl -XPOST localhost:8000/admin/chaos -H 'content-type: application/json' -d '{"profile":"slow_rag"}'`), follow the runbook, then reset with `{"profile":null}`. `mcp-grafana` setup: `docs/mcp-grafana-setup.md` (keep the token in the git-ignored `.env`).

### How to run it

```bash
git clone git@github.com:akshat280706/llm-observability-starter.git
cd llm-observability-starter
cp .env.example .env            # LLM_MODE=mock, no API key needed
docker compose up --build -d    # LGTM stack + demo-app
uv sync
uv run python demo/demo/traffic.py --requests 100 --interval 0.2
uv run python scripts/smoke.py  # every route, a PII request, every fault once; prints trace IDs
uv run pytest
```

- Grafana: http://localhost:3000 (admin/admin) · App: http://localhost:8000
- `scripts/smoke.py` prints `request | route | status | trace_id` for 11 cases and always resets chaos afterwards. Take a trace ID to Grafana -> Explore -> Tempo.
- Dashboard: http://localhost:3000/d/llm-support · Alerts: http://localhost:3000/alerting/list
- Do **not** run `docker compose down` or `up --build` on `otel-lgtm`: its data lives in the container's writable layer (see `docs/collector.md`).

### Faults we detect and which signal catches each

Details and triggers: [`docs/fault-map.md`](docs/fault-map.md). Drill-down steps: [`docs/demo-runbook.md`](docs/demo-runbook.md).

| Fault | How it fires | Signal that catches it | Status |
|---|---|---|---|
| Slow RAG | profile `slow_rag` | `rag.retrieve` span ~2100 ms; tail-sample slow policy | Spans, sampling, latency metrics (dashboard) work. No dedicated alert |
| Poor retrieval | profile `poor_retrieval` | `rag.top_score` < 0.05, `rag.docs_returned=1`; quality `low_retrieval`; tail-sample `top_score < 0.05` | Spans, sampling, quality failures work. Covered by the silent-failure alert |
| Empty retrieval | question like `zzz qqq` | `rag.docs_returned = 0`; quality `no_docs`; tail-sample policy | Spans, sampling, quality failures work |
| 429 bursts | profile `rate_limit` | Request span ERROR with `http.status_code=429`, no child spans; tail-sample error policy; WARN log in Loki | Spans, logs, sampling, error %/429 panels work. No dedicated alert |
| Runaway MCP retry loop | profile `mcp_retry_loop` | `mcp.tool_attempts = 3`, 3 sibling `execute_tool` spans; tail-sample `>= 3` | Spans, sampling, MCP panel and **MCP retry loop alert** work. Invisible to error-rate alerts |
| PII in prompts | any request | `scripts/pii_audit.py` (Tempo + Loki), collector `transform/redact` | Working, audit passes |
| Silent empty answer (HTTP 200) | profile `silent_bad` | Quality inspector: `llm.answer_grounded=false`, `llm.quality_reason=empty_answer`; kept by tail sampling | Detected; **silent-failure alert** fires |
| v2 prompt regression | profile `v2_regression` | `llm.prompt_version=v2`, ~3x `llm.cost_usd`, TTFT 360 vs 120 ms, input tokens 138 vs 46; tail-sample cost policy | Spans, sampling, v1 vs v2 cost panel work. No dedicated alert |
| Wrong-topic answer | natural (billing questions) | Quality inspector `ungrounded` (overlap < 0.20) | Check is live; with the mock model it flagged none of the healthy traffic, so not demonstrated |

### Not finished (honest list)

- [ ] **No TTFT or token panels.** The metrics are exported (`llm_ttft_seconds_*`, `llm_tokens_total`) but not on the dashboard.
- [ ] **The MCP "max attempts" panel is approximate.** It's `histogram_quantile(1, ...)` over buckets, not an exact max.
- [ ] **Only two alerts.** No dedicated alerts for slow RAG, 429 bursts or v2 cost regression; those show on dashboard panels only.
- [ ] **Exemplar dots on healthy requests can 404** in Tempo, because tail sampling dropped those traces (15/23 resolved in a check; all slow ones resolved).
- [ ] **Redaction is slightly weaker in the collector** than in Python: RE2 has no lookbehind, so it uses `\b`.
- [ ] **Possible lost spans after restart.** Four early `/agent` traces were missing their tool spans right after a container restart. Not proven, re-check after a rebuild.
- [ ] **Recreating `otel-lgtm` wipes Grafana state,** including the `mcp-grafana` service-account token; re-create it per `docs/mcp-grafana-setup.md`.

### Screenshots

> Replace each placeholder with an image in `docs/img/` and update the path.

| What | Placeholder |
|---|---|
| Tempo waterfall for one `/agent` request (API -> retrieve -> prompt -> chat -> tool -> MCP server) | `![Tempo waterfall](docs/img/tempo-waterfall.png)` |
| `scripts/smoke.py` output with trace IDs | `![smoke output](docs/img/smoke-output.png)` |
| `scripts/pii_audit.py` pass/fail table | `![PII audit](docs/img/pii-audit.png)` |
| Tail sampling on vs off (span counts) | `![sampling before/after](docs/img/sampling-before-after.png)` |
| Grafana overview dashboard | `![dashboard](docs/img/dashboard-overview.png)` |
| Grafana alert rule firing, with trace link | `![alert](docs/img/alert-firing.png)` |
| `mcp-grafana` answering a triage question | `![mcp-grafana triage](docs/img/mcp-grafana-triage.png)` |