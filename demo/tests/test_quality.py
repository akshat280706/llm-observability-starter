from demo.quality import (
    MIN_TOP_RETRIEVAL_SCORE,
    check_quality,
)
from llm_obs import telemetry as T


def test_empty_answer_rule():
    result = check_quality("  ", [{"content": "refund policy"}], [0.9])
    assert result.reason == T.REASON_EMPTY_ANSWER
    assert not result.grounded


def test_no_docs_rule():
    result = check_quality("Refunds are available within thirty days.", [], [0.9])
    assert result.reason == T.REASON_NO_DOCS


def test_low_retrieval_rule():
    result = check_quality(
        "Refunds are available within thirty days.",
        [{"content": "refunds available within thirty days"}],
        [MIN_TOP_RETRIEVAL_SCORE - 0.01],
    )
    assert result.reason == T.REASON_LOW_RETRIEVAL


def test_ungrounded_rule():
    result = check_quality(
        "Purple bicycles travel quickly through quiet forests.",
        [{"content": "Refund requests must arrive within thirty days of purchase."}],
        [0.9],
    )
    assert result.reason == T.REASON_UNGROUNDED
    assert not result.grounded


def test_supported_answer_passes():
    result = check_quality(
        "Customers can request a refund within 30 days of purchase.",
        [{"title": "Refund Policy", "content": "Customers can request a refund within 30 days of purchase."}],
        [0.9],
    )
    assert result.grounded
    assert result.reason is None
    assert result.overlap > 0.5
