import logging
from collections.abc import AsyncGenerator

from config import settings
from utils.llm_client import get_llm_client

logger = logging.getLogger(__name__)

# User-facing failure messages streamed when synthesis can't complete. They are surfaced to
# the user (so they get feedback) but the router uses these markers to AVOID persisting a
# failed reading as if it were real conversation history.
_ERR_GENERIC = "\n\nI encountered an error generating your reading. Please try again."
_ERR_LIMIT = ("\n\nThe astrology AI service has reached its daily usage limit. "
              "Your chart analysis is complete, but the written summary can't be "
              "generated right now — please try again later.")
ERROR_MARKERS = (_ERR_GENERIC, _ERR_LIMIT)

# Set True by stream_response whenever a reading was produced by a degraded-tier model
# (trimmed prompt / small model). Read by the router for telemetry; reset per call.
last_degraded: bool = False

# Low temperature: the verdict and chart facts are deterministic, so we want a faithful,
# repeatable narration — NOT creative variation. High temp was the main reason re-asking
# the same question produced different (and drifting) answers.
_SCRIBE_TEMPERATURE = 0.35


def is_error_reply(text: str) -> bool:
    """True if the streamed text ended in a synthesis-failure sentinel (don't persist it)."""
    return any(text.rstrip().endswith(m.rstrip()) for m in ERROR_MARKERS)


def _model_kwargs(model: str) -> dict:
    """Per-model extras. gpt-oss-* on Groq are reasoning models: pin the effort so latency
    stays predictable (their answer still streams via delta.content; reasoning is separate).
    Passed via extra_body — older openai SDKs reject reasoning_effort as a named kwarg."""
    if "gpt-oss" in model:
        return {"extra_body": {"reasoning_effort": settings.gpt_oss_reasoning_effort}}
    return {}


async def _stream_with_model(
    messages: list[dict], model: str, max_tokens: int = 2400
) -> AsyncGenerator[str, None]:
    stream = await get_llm_client().chat.completions.create(
        model=model, messages=messages, temperature=_SCRIBE_TEMPERATURE,
        max_tokens=max_tokens, stream=True, **_model_kwargs(model),
    )
    async for chunk in stream:
        content = chunk.choices[0].delta.content
        if content:
            yield content


def _is_rate_limit(exc: Exception) -> bool:
    return "rate_limit" in str(exc).lower() or "429" in str(exc)


def _approx_tokens(text: str) -> int:
    return len(text) // 4  # rough chars-per-token estimate, good enough for budgeting


def _trim_messages(messages: list[dict], max_input_tokens: int) -> list[dict]:
    """Shrink the prompt to fit a tighter-budget fallback model (e.g. 8b at 6k TPM).

    Keeps every message but truncates the single largest one (the context-heavy system
    prompt with retrieved chunks), preserving its head (instructions + chart/verdict) and
    tail (output-format rules) — the bulky middle retrieval context is what gets cut."""
    total = sum(_approx_tokens(m.get("content", "")) for m in messages)
    if total <= max_input_tokens:
        return messages
    trimmed = [dict(m) for m in messages]
    idx = max(range(len(trimmed)), key=lambda i: len(trimmed[i].get("content", "")))
    others = total - _approx_tokens(trimmed[idx]["content"])
    allowed_chars = max(2000, (max_input_tokens - others)) * 4
    content = trimmed[idx]["content"]
    if len(content) > allowed_chars:
        head = content[: int(allowed_chars * 0.7)]
        tail = content[-int(allowed_chars * 0.3):]
        trimmed[idx]["content"] = (
            head + "\n\n[... supporting detail trimmed to fit the fallback model ...]\n\n" + tail
        )
    return trimmed


def _fallback_chain() -> list[tuple[str, int, bool]]:
    """(model, max_tokens, trim_prompt) attempts in order. The mid-chain fallback is a
    same-tier model in a SEPARATE provider quota bucket (full prompt, full quality); only
    the last resort is the small model with a trimmed prompt."""
    primary = settings.openai_synthesis_model
    chain: list[tuple[str, int, bool]] = [(primary, 2400, False)]
    mid = settings.openai_fallback_model
    if mid and mid != primary:
        chain.append((mid, 2400, False))
    small = settings.openai_reasoning_model
    if small and small not in {m for m, _, _ in chain}:
        chain.append((small, 1500, True))
    return chain


async def stream_response(messages: list[dict]) -> AsyncGenerator[str, None]:
    """Stream the synthesis through the fallback chain: primary -> same-tier model in a
    separate quota bucket -> small model with a trimmed prompt. Sets `last_degraded` when
    anything below the primary produced the reading, so the router can log/flag it."""
    global last_degraded
    last_degraded = False
    chain = _fallback_chain()
    last_exc: Exception | None = None
    for tier, (model, max_tokens, trim) in enumerate(chain):
        msgs = _trim_messages(messages, 3800) if trim else messages
        emitted = False
        try:
            async for token in _stream_with_model(msgs, model, max_tokens):
                emitted = True
                yield token
            last_degraded = tier > 0
            if last_degraded:
                logger.warning("Reading produced by fallback tier %d (%s)", tier, model)
            return
        except Exception as exc:
            last_exc = exc
            logger.warning("Synthesis model '%s' failed: %s", model, exc)
            # Don't switch models mid-answer (would duplicate text); only fall through on a
            # clean failure before any output.
            if emitted:
                yield _ERR_GENERIC
                return
    if last_exc is not None and _is_rate_limit(last_exc):
        yield _ERR_LIMIT
    else:
        yield _ERR_GENERIC


async def generate_response(messages: list[dict]) -> str:
    """One-shot auxiliary completion (classification, memory extraction, summaries)."""
    model = settings.openai_classifier_model
    response = await get_llm_client().chat.completions.create(
        model=model, messages=messages, temperature=0.3, max_tokens=800,
        **_model_kwargs(model),
    )
    return response.choices[0].message.content or ""


async def generate_checked(messages: list[dict], max_tokens: int = 600) -> str:
    """Completion on the cheap CHECKER model (own quota bucket) — used by quality gates
    (faithfulness corrections, coverage addenda, judge passes) so they keep working even
    when the narrator bucket is exhausted. Falls back to the classifier model if unset."""
    model = settings.openai_checker_model or settings.openai_classifier_model
    response = await get_llm_client().chat.completions.create(
        model=model, messages=messages, temperature=0.2, max_tokens=max_tokens,
        **_model_kwargs(model),
    )
    return response.choices[0].message.content or ""
