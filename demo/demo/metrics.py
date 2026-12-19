from __future__ import annotations

from opentelemetry import metrics
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View

from llm_obs import telemetry as T

LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 15.0, 30.0)
ATTEMPT_BUCKETS = (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0)

METER = metrics.get_meter("llm_obs.metrics")

REQUESTS_TOTAL = METER.create_counter(
    T.M_REQUESTS,
    description="Total LLM requests",
)
REQUEST_DURATION = METER.create_histogram(
    T.M_REQUEST_DURATION,
    unit="s",
    description="Request duration in seconds",
)
RAG_DURATION = METER.create_histogram(
    T.M_RETRIEVAL_DURATION,
    unit="s",
    description="RAG retrieval duration in seconds",
)
TTFT_SECONDS = METER.create_histogram(
    T.M_TTFT,
    unit="s",
    description="Time to first token in seconds",
)
TOKENS_TOTAL = METER.create_counter(
    T.M_TOKENS,
    description="Total LLM tokens",
)
COST_USD_TOTAL = METER.create_counter(
    T.M_COST,
    unit="USD",
    description="Cumulative LLM cost in USD",
)
QUALITY_FAILURES_TOTAL = METER.create_counter(
    T.M_QUALITY_FAILURES,
    description="Total LLM answer quality failures",
)
TOOL_ATTEMPTS = METER.create_histogram(
    T.M_TOOL_ATTEMPTS,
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
        T.M_REQUEST_DURATION,
        T.M_RETRIEVAL_DURATION,
        T.M_TTFT,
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
            instrument_name=T.M_TOOL_ATTEMPTS,
            aggregation=ExplicitBucketHistogramAggregation(boundaries=list(ATTEMPT_BUCKETS)),
        )
    )
    return views


def record_request(route: str, prompt_version: str, status_code: int, duration_s: float) -> None:
    REQUESTS_TOTAL.add(
        1,
        T.labels(
            T.M_REQUESTS,
            route=route,
            prompt_version=prompt_version,
            status=_status_bucket(status_code),
        ),
    )
    REQUEST_DURATION.record(
        duration_s,
        T.labels(
            T.M_REQUEST_DURATION,
            route=route,
            prompt_version=prompt_version,
        ),
    )


def record_retrieval(route: str, duration_s: float) -> None:
    RAG_DURATION.record(duration_s, T.labels(T.M_RETRIEVAL_DURATION, route=route))


def record_ttft(route: str, model: str, seconds: float) -> None:
    TTFT_SECONDS.record(seconds, T.labels(T.M_TTFT, route=route, model=model))


def record_llm_usage(
    model: str,
    prompt_version: str,
    input_tokens: int,
    output_tokens: int,
    cost_usd: float | None = None,
) -> None:
    TOKENS_TOTAL.add(
        input_tokens,
        T.labels(T.M_TOKENS, model=model, type="input", prompt_version=prompt_version),
    )
    TOKENS_TOTAL.add(
        output_tokens,
        T.labels(T.M_TOKENS, model=model, type="output", prompt_version=prompt_version),
    )
    if cost_usd is not None:
        COST_USD_TOTAL.add(
            float(cost_usd),
            T.labels(T.M_COST, model=model, prompt_version=prompt_version),
        )


def record_quality_failure(route: str, reason: str, prompt_version: str) -> None:
    QUALITY_FAILURES_TOTAL.add(
        1,
        T.labels(
            T.M_QUALITY_FAILURES,
            route=route,
            reason=reason,
            prompt_version=prompt_version,
        ),
    )


def record_tool_attempts(tool: str, attempts: int) -> None:
    TOOL_ATTEMPTS.record(attempts, T.labels(T.M_TOOL_ATTEMPTS, tool=tool))