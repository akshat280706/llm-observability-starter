from __future__ import annotations

from opentelemetry import metrics
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View

try:
    from llm_obs import telemetry as T  # type: ignore
except Exception:  # pragma: no cover
    T = None

LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 15.0, 30.0)
ATTEMPT_BUCKETS = (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0)

REQUESTS_TOTAL_NAME = getattr(T, "METRIC_REQUESTS_TOTAL", "llm_requests_total")
REQUEST_DURATION_NAME = getattr(T, "METRIC_REQUEST_DURATION_SECONDS", "llm_request_duration_seconds")
RAG_DURATION_NAME = getattr(T, "METRIC_RAG_DURATION_SECONDS", "rag_retrieval_duration_seconds")
TTFT_SECONDS_NAME = getattr(T, "METRIC_TTFT_SECONDS", "llm_ttft_seconds")
TOKENS_TOTAL_NAME = getattr(T, "METRIC_TOKENS_TOTAL", "llm_tokens_total")
COST_USD_TOTAL_NAME = getattr(T, "METRIC_COST_USD_TOTAL", "llm_cost_usd_total")
QUALITY_FAILURES_TOTAL_NAME = getattr(T, "METRIC_QUALITY_FAILURES_TOTAL", "llm_quality_failures_total")
TOOL_ATTEMPTS_NAME = getattr(T, "METRIC_TOOL_ATTEMPTS", "mcp_tool_attempts")

METER = metrics.get_meter("llm_obs.metrics")

REQUESTS_TOTAL = METER.create_counter(
    REQUESTS_TOTAL_NAME,
    description="Total LLM requests",
)
REQUEST_DURATION = METER.create_histogram(
    REQUEST_DURATION_NAME,
    unit="s",
    description="Request duration in seconds",
)
RAG_DURATION = METER.create_histogram(
    RAG_DURATION_NAME,
    unit="s",
    description="RAG retrieval duration in seconds",
)
TTFT_SECONDS = METER.create_histogram(
    TTFT_SECONDS_NAME,
    unit="s",
    description="Time to first token in seconds",
)
TOKENS_TOTAL = METER.create_counter(
    TOKENS_TOTAL_NAME,
    description="Total LLM tokens",
)
COST_USD_TOTAL = METER.create_counter(
    COST_USD_TOTAL_NAME,
    unit="USD",
    description="Cumulative LLM cost in USD",
)
QUALITY_FAILURES_TOTAL = METER.create_counter(
    QUALITY_FAILURES_TOTAL_NAME,
    description="Total LLM answer quality failures",
)
TOOL_ATTEMPTS = METER.create_histogram(
    TOOL_ATTEMPTS_NAME,
    description="MCP tool attempts per call",
)


def _status_bucket(status_code: int) -> str:
    if status_code == 429:
        return "429"
    if 200 <= status_code < 300:
        return "2xx"
    if 400 <= status_code < 500:
        return "4xx"
    return "5xx"


def metric_views() -> list[View]:
    latency_names = (
        REQUEST_DURATION_NAME,
        RAG_DURATION_NAME,
        TTFT_SECONDS_NAME,
    )
    views: list[View] = [
        View(
            instrument_name=name,
            aggregation=ExplicitBucketHistogramAggregation(boundaries=list(LATENCY_BUCKETS)),
        )
        for name in latency_names
    ]
    views.append(
        View(
            instrument_name=TOOL_ATTEMPTS_NAME,
            aggregation=ExplicitBucketHistogramAggregation(boundaries=list(ATTEMPT_BUCKETS)),
        )
    )
    return views


def record_request(route: str, prompt_version: str, status_code: int, duration_s: float) -> None:
    REQUESTS_TOTAL.add(
        1,
        {
            "route": route,
            "prompt_version": prompt_version,
            "status": _status_bucket(status_code),
        },
    )
    REQUEST_DURATION.record(
        duration_s,
        {
            "route": route,
            "prompt_version": prompt_version,
        },
    )


def record_retrieval(route: str, duration_s: float) -> None:
    RAG_DURATION.record(duration_s, {"route": route})


def record_ttft(route: str, model: str, seconds: float) -> None:
    TTFT_SECONDS.record(seconds, {"route": route, "model": model})


def record_llm_usage(
    model: str,
    prompt_version: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float | None = None,
) -> None:
    TOKENS_TOTAL.add(
        input_tokens,
        {"model": model, "type": "input", "prompt_version": prompt_version},
    )
    TOKENS_TOTAL.add(
        output_tokens,
        {"model": model, "type": "output", "prompt_version": prompt_version},
    )
    if cost_usd is not None:
        COST_USD_TOTAL.add(
            float(cost_usd),
            {"model": model, "prompt_version": prompt_version},
        )


def record_quality_failure(route: str, reason: str, prompt_version: str) -> None:
    QUALITY_FAILURES_TOTAL.add(
        1,
        {"route": route, "reason": reason, "prompt_version": prompt_version},
    )


def record_tool_attempts(tool: str, attempts: int) -> None:
    TOOL_ATTEMPTS.record(attempts, {"tool": tool})