import asyncio
import hashlib
import os
import re
import time
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

from llm_obs import telemetry as T
from llm_obs.pricing import compute_cost
from llm_obs.telemetry import instrument_app, safe_attr, setup_telemetry

from .mcp_tools import router as mcp_router
from .metrics import (
    metric_views,
    record_llm_usage,
    record_request,
    record_retrieval,
    record_tool_attempts,
    record_ttft,
)


# ---------------------------------------------------------
# Configuration
# ---------------------------------------------------------

LLM_MODE = os.getenv("LLM_MODE", "mock").lower()
MCP_BASE_URL = os.getenv("MCP_BASE_URL", "http://127.0.0.1:8000")

ACTIVE_CHAOS_PROFILE: str | None = None

tracer, meter, logger = setup_telemetry("customer-support-demo", views=metric_views())

# Mock mode has no real price. Cost it as this model so v1-vs-v2 cost
# regressions are visible in llm.cost_usd (pricing.py returns 0.0 for "mock").
MOCK_PRICE_AS = os.getenv("MOCK_PRICE_AS", "gpt-4o-mini")


def record_error(span: Span, exc: BaseException) -> None:
    """Mark span ERROR with a redacted, truncated message (may contain prompt text)."""
    msg = T.redact(str(exc))[:200]
    span.set_status(Status(StatusCode.ERROR, msg))
    span.add_event(
        "exception",
        {"exception.type": type(exc).__name__, "exception.message": msg},
    )


def reject_rate_limited(route: str) -> None:
    """Simulated 429: mark the request span ERROR, then raise."""
    exc = HTTPException(status_code=429, detail="Simulated rate limit")
    span = trace.get_current_span()
    span.set_attribute(T.LLM_ROUTE, route)
    record_error(span, exc)
    logger.warning("rate limited route=%s", route)
    raise exc


@contextmanager
def track_request(route: str, prompt_version: str):
    """Record request count, bucketed status, and duration once per request."""
    t0 = time.perf_counter()
    status_code = 200
    try:
        yield
    except HTTPException as exc:
        status_code = exc.status_code
        raise
    except Exception:
        status_code = 500
        raise
    finally:
        record_request(route, prompt_version, status_code, time.perf_counter() - t0)


# ---------------------------------------------------------
# Customer Support Knowledge Base
# ---------------------------------------------------------

KNOWLEDGE_BASE = [
    {
        "id": "refund-policy",
        "title": "Refund Policy",
        "content": (
            "Customers can request a refund within 30 days of purchase. "
            "Refund requests must include the order ID. Approved refunds "
            "are returned to the original payment method within 5-7 business days."
        ),
    },
    {
        "id": "billing-sla",
        "title": "Billing Support SLA",
        "content": (
            "Billing queries receive an initial response within 24 business "
            "hours. Duplicate charges and failed payments are treated as "
            "high-priority billing incidents."
        ),
    },
    {
        "id": "pricing-tiers",
        "title": "Pricing Tiers",
        "content": (
            "Basic costs $19 per month and includes 1 user. Pro costs "
            "$49 per month and includes 5 users. Enterprise pricing is "
            "custom and includes dedicated support."
        ),
    },
    {
        "id": "ticket-escalation",
        "title": "Ticket Escalation",
        "content": (
            "Customers can request escalation when an issue remains "
            "unresolved after the initial support response. Critical "
            "account access and payment issues should be marked urgent."
        ),
    },
]


# ---------------------------------------------------------
# Request and response models
# ---------------------------------------------------------

class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    prompt_version: str = "v1"
    user_id: str = "demo-user"
    session_id: str = "demo-session"
    email: str = "alex@example.com"
    phone: str = "+91-9876543210"
    pan: str = "ABCDE1234F"


class AgentRequest(AskRequest):
    customer_email: str | None = None
    issue: str = "Customer needs help with a billing question"


class ChaosRequest(BaseModel):
    profile: str | None = None


VALID_CHAOS_PROFILES = {
    None,
    "slow_rag",
    "poor_retrieval",
    "rate_limit",
    "mcp_retry_loop",
    "silent_bad",
    "v2_regression",
}


def fake_embedding(text: str, dimensions: int = 128) -> list[float]:
    """Generate a deterministic local embedding for offline retrieval."""

    vector = [0.0] * dimensions

    for word in re.findall(r"\w+", text.lower()):
        digest = hashlib.sha256(word.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions

        # Use the final digest bit to determine the direction.
        value = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += value

    # Normalize the vector.
    magnitude = sum(value * value for value in vector) ** 0.5

    if magnitude:
        vector = [value / magnitude for value in vector]

    return vector


def cosine_similarity(
    vector_a: list[float],
    vector_b: list[float],
) -> float:
    """Calculate cosine similarity between two vectors."""

    return sum(
        a * b for a, b in zip(vector_a, vector_b)
    )


# ---------------------------------------------------------
# Pipeline stage 1: Retrieve
# ---------------------------------------------------------

async def retrieve(question: str, route: str = "/rag") -> list[dict[str, Any]]:
    """Retrieve relevant customer-support documents.

    Each returned doc carries its cosine similarity under "score".
    """
    with tracer.start_as_current_span(T.SPAN_RETRIEVE) as span:
        span.set_attribute(T.LLM_ROUTE, route)
        t0 = time.perf_counter()
        documents = await _retrieve(question)
        record_retrieval(route, time.perf_counter() - t0)
        scores = [document["score"] for document in documents]
        span.set_attribute(T.RAG_DOCS_RETURNED, len(documents))
        span.set_attribute(T.RAG_TOP_SCORE, max(scores, default=0.0))
        return documents


async def _retrieve(question: str) -> list[dict[str, Any]]:
    question_vector = fake_embedding(question)

    if ACTIVE_CHAOS_PROFILE == "slow_rag":
        await asyncio.sleep(2.1)

    if ACTIVE_CHAOS_PROFILE == "poor_retrieval":
        document = {
            "id": "irrelevant-document",
            "title": "Unrelated Information",
            "content": "The weather forecast is sunny today.",
        }
        # Score it honestly so low relevance shows up in rag.top_score.
        score = cosine_similarity(
            question_vector,
            fake_embedding(f"{document['title']} {document['content']}"),
        )
        return [{**document, "score": score}]

    scored_documents = []

    for document in KNOWLEDGE_BASE:
        document_text = f"{document['title']} {document['content']}"
        document_vector = fake_embedding(document_text)

        score = cosine_similarity(question_vector, document_vector)
        scored_documents.append((score, document))

    scored_documents.sort(key=lambda item: item[0], reverse=True)

    return [
        {**document, "score": score}
        for score, document in scored_documents[:2]
        if score > 0
    ]


# ---------------------------------------------------------
# Pipeline stage 2: Construct prompt
# ---------------------------------------------------------

def construct_prompt(
    question: str,
    documents: list[dict[str, Any]],
    prompt_version: str = "v1",
    route: str = "/rag",
) -> str:
    """Build the prompt using retrieved knowledge-base content."""
    with tracer.start_as_current_span(T.SPAN_PROMPT) as span:
        span.set_attribute(T.LLM_PROMPT_VERSION, prompt_version)
        span.set_attribute(T.LLM_ROUTE, route)
        prompt = _construct_prompt(question, documents, prompt_version)
        return prompt


def _construct_prompt(
    question: str,
    documents: list[dict[str, Any]],
    prompt_version: str,
) -> str:
    context = "\n".join(
        f"{document['title']}: {document['content']}"
        for document in documents
    )

    if prompt_version == "v2":
        return (
            "You are a customer support assistant. "
            "Answer the customer using the context below. "
            "Be detailed and repeat relevant information where possible. "
            "Provide a lengthy explanation.\n\n"
            f"Context:\n{context}\n\n"
            f"Customer question: {question}"
        )

    return (
        "You are a helpful customer support assistant. "
        "Answer briefly using only the supplied context. "
        "If the context does not contain the answer, say so.\n\n"
        f"Context:\n{context}\n\n"
        f"Customer question: {question}"
    )


# ---------------------------------------------------------
# Pipeline stage 3: Infer
# ---------------------------------------------------------

async def infer(
    prompt: str,
    prompt_version: str = "v1",
    route: str = "/rag",
) -> dict[str, Any]:
    """Generate an answer using mock, Ollama, or OpenAI mode."""
    model = {
        "openai": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        "ollama": os.getenv("OLLAMA_MODEL", "llama3.2"),
    }.get(LLM_MODE, LLM_MODE)

    with tracer.start_as_current_span(T.SPAN_CHAT.format(model=model)) as span:
        span.set_attribute(T.GEN_AI_OPERATION_NAME, "chat")
        span.set_attribute(T.GEN_AI_SYSTEM, LLM_MODE)
        span.set_attribute(T.GEN_AI_REQUEST_MODEL, model)
        span.set_attribute(T.LLM_PROMPT_VERSION, prompt_version)
        try:
            result = await _infer(prompt, prompt_version)
        except Exception as exc:
            record_error(span, exc)
            raise

        price_model = MOCK_PRICE_AS if LLM_MODE == "mock" else model
        result["cost_usd"] = compute_cost(
            price_model, result["input_tokens"], result["output_tokens"]
        ) or 0.0
        span.set_attribute(T.GEN_AI_USAGE_INPUT_TOKENS, result["input_tokens"])
        span.set_attribute(T.GEN_AI_USAGE_OUTPUT_TOKENS, result["output_tokens"])
        span.set_attribute(T.LLM_COST_USD, result["cost_usd"])

        # Non-streaming LLM: measures simulated TTFT in mock mode, or full inference latency otherwise.
        record_ttft(route, model, result["ttft_ms"] / 1000.0)
        record_llm_usage(
            model,
            prompt_version,
            result["input_tokens"],
            result["output_tokens"],
            cost_usd=result["cost_usd"],
        )
        return result


async def _infer(prompt: str, prompt_version: str) -> dict[str, Any]:
    start_time = time.perf_counter()

    if LLM_MODE == "mock":
        prompt_lower = prompt.lower()

        # Simulate poor retrieval: irrelevant context must not produce
        # a confident customer-support answer.
        if "weather forecast" in prompt_lower:
            answer = (
                "I could not find relevant information in the customer "
                "support knowledge base to answer that question."
            )
        elif "refund" in prompt_lower and "refund policy" in prompt_lower:
            answer = (
                "Refund requests can be submitted within 30 days of "
                "purchase. Approved refunds are returned within "
                "5-7 business days."
            )
        elif "billing" in prompt_lower or "payment" in prompt_lower:
            answer = (
                "Billing queries receive an initial response within "
                "24 business hours. Duplicate charges are high priority."
            )
        elif "pricing" in prompt_lower or "price" in prompt_lower:
            answer = (
                "Our Basic plan costs $19/month, Pro costs $49/month, "
                "and Enterprise pricing is custom."
            )
        elif "escalat" in prompt_lower:
            answer = (
                "You can request ticket escalation if your issue "
                "remains unresolved. Critical payment and account "
                "access issues should be marked urgent."
            )
        else:
            answer = (
                "I could not find enough information in the customer "
                "support knowledge base to answer that question."
            )

        # Simulated time-to-first-token for offline observability exercises.
        simulated_ttft_ms = 120.0 if prompt_version == "v1" else 360.0

        await asyncio.sleep(simulated_ttft_ms / 1000)

        input_tokens = len(prompt.split()) // 2
        output_tokens = len(answer.split())
        token_count = max(1, input_tokens + output_tokens)

        if prompt_version == "v2":
            token_count *= 3
            input_tokens *= 3
            output_tokens *= 3

    elif LLM_MODE == "ollama":
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                os.getenv("OLLAMA_URL", "http://localhost:11434/api/generate"),
                json={
                    "model": os.getenv("OLLAMA_MODEL", "llama3.2"),
                    "prompt": prompt,
                    "stream": False,
                },
            )
            response.raise_for_status()
            result = response.json()

        answer = result.get("response", "")
        input_tokens = result.get("prompt_eval_count", 0)
        output_tokens = result.get("eval_count", 0)
        token_count = input_tokens + output_tokens

    elif LLM_MODE == "openai":
        api_key = os.getenv("OPENAI_API_KEY")

        if not api_key:
            raise HTTPException(
                status_code=503,
                detail="OPENAI_API_KEY is required when LLM_MODE=openai",
            )

        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            response.raise_for_status()
            result = response.json()

        answer = result