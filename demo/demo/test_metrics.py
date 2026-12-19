import sys
from pathlib import Path

from opentelemetry import metrics as otel_metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

# Ensure demo/demo/metrics.py is importable regardless of where pytest is run from
sys.path.insert(0, str(Path(__file__).resolve().parent))
import metrics as m  # noqa: E402

reader = InMemoryMetricReader()
provider = MeterProvider(metric_readers=[reader], views=m.metric_views())
otel_metrics.set_meter_provider(provider)


def _collect_by_name():
    data = reader.get_metrics_data()
    out = {}
    for rm in data.resource_metrics:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                out[metric.name] = metric
    return out


def test_all_metrics_recorded_with_bounded_labels_and_buckets():
    m.record_request("/ask", "v1", 200, 0.42)
    m.record_request("/ask", "v2", 429, 0.12)
    m.record_retrieval("/rag", 0.35)
    m.record_ttft("/ask", "mock-llm", 0.18)
    m.record_llm_usage("mock-llm", "v2", 120, 45, cost_usd=0.003)
    m.record_quality_failure("/rag", "ungrounded", "v2")
    m.record_tool_attempts("create_ticket", 3)

    collected = _collect_by_name()

    expected_names = {
        "llm_requests_total",
        "llm_request_duration_seconds",
        "rag_retrieval_duration_seconds",
        "llm_ttft_seconds",
        "llm_tokens_total",
        "llm_cost_usd_total",
        "llm_quality_failures_total",
        "mcp_tool_attempts",
    }
    assert expected_names.issubset(collected.keys())

    # Check status bucketing (200 -> 2xx, 429 -> 429)
    req_points = collected["llm_requests_total"].data.data_points
    statuses = {dp.attributes["status"] for dp in req_points}
    assert statuses == {"2xx", "429"}

    # Check tokens split by input/output
    tok_points = collected["llm_tokens_total"].data.data_points
    tok_by_type = {dp.attributes["type"]: dp.value for dp in tok_points}
    assert tok_by_type == {"input": 120, "output": 45}

    # Check cost recorded
    cost_dp = collected["llm_cost_usd_total"].data.data_points[0]
    assert cost_dp.value == 0.003
    assert dict(cost_dp.attributes) == {"model": "mock-llm", "prompt_version": "v2"}

    # Check quality failure (Hreday's hook)
    qf_dp = collected["llm_quality_failures_total"].data.data_points[0]
    assert qf_dp.value == 1
    assert dict(qf_dp.attributes) == {
        "route": "/rag",
        "reason": "ungrounded",
        "prompt_version": "v2",
    }

    # Check explicit histogram buckets applied via metric_views()
    dur_dp = collected["llm_request_duration_seconds"].data.data_points[0]
    assert list(dur_dp.explicit_bounds) == list(m.LATENCY_BUCKETS)

    tool_dp = collected["mcp_tool_attempts"].data.data_points[0]
    assert list(tool_dp.explicit_bounds) == list(m.ATTEMPT_BUCKETS)
    assert dict(tool_dp.attributes) == {"tool": "create_ticket"}