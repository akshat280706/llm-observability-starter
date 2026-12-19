# Tail sampling results

Config: `docker/otel-lgtm/otelcol-config.yaml`, traces pipeline only:
`memory_limiter -> transform/redact -> tail_sampling -> batch`, `decision_wait: 10s`.
Toggle: `bash scripts/sampling.sh off|on|status`. Re-measure: `bash scripts/sampling_benchmark.sh 200`.

## Result (2026-12-19, same workload both runs: `traffic.py --requests 200` + `scripts/smoke.py`)

| sampling | spans in | spans kept | saved |
|---|---|---|---|
| OFF | 2493 | 2493 | 0% |
| **ON** | 2447 | **399** | **84%** |

Source: the collector's own counters (`otelcol_receiver_accepted_spans`, `otelcol_exporter_sent_spans{exporter="otlp_http/traces"}`), reset by the reload at the start of each run. `dropped_too_early` = 0, `policy_evaluation_error` = 0.

ON run, traces kept per policy (a trace can match several):

| policy | kept | TraceQL matches in Tempo (ON window) |
|---|---|---|
| errors (status ERROR, incl. 429) | 3 | `{ status = error }` → 3 |
| slow (> 1500 ms) | 6 | `{ duration > 1500ms }` → 6 |
| mcp-retries (`mcp.tool_attempts >= 3`) | 2 | `{ span.mcp.tool_attempts >= 3 }` → 2 |
| no-docs (`rag.docs_returned == 0`) | 1 | `{ span.rag.docs_returned = 0 }` → 1 |
| low-retrieval (`rag.top_score < 0.05`) | 5 | `{ span.rag.top_score < 0.05 }` → 5 |
| high-cost (`llm.cost_usd > 2.5e-5`) | 2 | `{ span.llm.cost_usd > 0.000025 }` → 2 |
| ungrounded (`llm.answer_grounded == false`) | 0 | attribute not emitted yet (see below) |
| baseline-10pct | 23 | — |

Policy kept-counts equal the TraceQL hits, so every ON-run trace matching a keep rule is in Tempo.
Per-trace check, smoke run with sampling ON (`/tmp/smoke-on.txt`): **kept** no-docs `4d907bcd…`, slow_rag `65859a56…`, poor_retrieval `6942d6c0…`, rate_limit 429 `dcf16a35…`, mcp_retry_loop `4bf5e7ae…`, v2_regression `2d6a2630…`. **Dropped** (healthy, as intended): the 4 baseline requests. **Dropped (gap):** silent_bad `065f3a3c…`.

## Thresholds and why
- **slow = 1500 ms, not 3000:** slow_rag traces are ~2.2 s, healthy ones 0.12–0.36 s. 3000 ms dropped slow_rag in testing.
- **high-cost = 2.5e-5 USD:** real data (129 traces) was all v1: p50 1.75e-5, p90 1.785e-5, max 1.845e-5. v2 ≈ 5.3e-5. A literal p90 cut would keep ~10% of ordinary v1 traffic, so the threshold sits between v1 max and v2.
- **low-retrieval = 0.05, not 0.1:** one ordinary traffic.py question scores 0.071 (14/135 retrievals). 0.1 would keep ~13% of healthy traces; the faults score 0.
- **ottl_condition, not numeric_attribute:** numeric_attribute takes int64 bounds, which can't express 2.5e-5.

## Gaps
- **silent_bad is not kept:** nothing sets `llm.answer_grounded` / `llm.quality_reason` until Hreday's quality hook lands. The `ungrounded` policy is already in place and will start keeping these automatically.
- Each collector reload resets the `otelcol_*` counters; the PromQL below uses `rate`/`increase`, which handle resets.

## Grafana panels (PromQL)

Spans received:
```promql
sum(rate(otelcol_receiver_accepted_spans_total[$__rate_interval]))
```
Spans kept (exported to Tempo after sampling):
```promql
sum(rate(otelcol_exporter_sent_spans_total{exporter="otlp_http/traces"}[$__rate_interval]))
```
Optional extras:
```promql
# % saved
1 - sum(increase(otelcol_exporter_sent_spans_total{exporter="otlp_http/traces"}[$__range])) / sum(increase(otelcol_receiver_accepted_spans_total[$__range]))
# traces kept, by policy
sum by (policy) (increase(otelcol_processor_tail_sampling_count_traces_sampled_total{sampled="true"}[$__rate_interval]))
```
