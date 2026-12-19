from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Sequence

from opentelemetry import trace

from llm_obs import telemetry as T
from demo import metrics

MIN_ANSWER_CHARACTERS = 12
MIN_TOP_RETRIEVAL_SCORE = 0.05  # matches collector tail-sampling low-retrieval threshold
MIN_WORD_OVERLAP = 0.20
STOPWORDS = frozenset("a an and are as at be by can could for from had has have how i in is it of on or our the their this to we what when where which with you your".split())
logger = logging.getLogger("customer-support-demo.quality")

@dataclass(frozen=True)
class QualityResult:
    grounded: bool
    reason: str | None
    overlap: float

def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS}

def check_quality(answer: str, docs: Sequence[dict[str, Any]], scores: Sequence[float] | None) -> QualityResult:
    """Evaluate answer length, document availability, score, then word overlap."""
    if not answer or len(answer.strip()) < MIN_ANSWER_CHARACTERS:
        return QualityResult(False, T.REASON_EMPTY_ANSWER, 0.0)
    if not docs:
        return QualityResult(False, T.REASON_NO_DOCS, 0.0)
    if not scores or max(scores) < MIN_TOP_RETRIEVAL_SCORE:
        return QualityResult(False, T.REASON_LOW_RETRIEVAL, 0.0)
    answer_words = _words(answer)
    evidence = _words(" ".join(f"{d.get('title', '')} {d.get('content', '')}" for d in docs))
    overlap = len(answer_words & evidence) / len(answer_words) if answer_words else 0.0
    if overlap < MIN_WORD_OVERLAP:
        return QualityResult(False, T.REASON_UNGROUNDED, overlap)
    return QualityResult(True, None, overlap)

def apply_quality(span: trace.Span, result: QualityResult, route: str, prompt_version: str) -> None:
    """Attach quality attributes and log a failure without prompt or answer content."""
    T.safe_attr(span, T.LLM_ANSWER_GROUNDED, result.grounded)
    if result.reason:
        T.safe_attr(span, T.LLM_QUALITY_REASON, result.reason)
        logger.warning("Answer quality check failed: route=%s prompt_version=%s reason=%s overlap=%.3f", route, prompt_version, result.reason, result.overlap)
        metrics.record_quality_failure(route, result.reason, prompt_version)
