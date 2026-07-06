"""
Coverage guarantee — make sure the narration actually mentions every very-high signature.

The signature engine surfaces the chart's strongest, most-supported themes and the prompt is
told to LEAD with them. That's soft. This module is the hard backstop: after the reading
streams, it checks whether each required signature actually appears in the prose (by theme
keywords, since the narrative paraphrases). Any that were dropped are handed to a short,
plain-language continuation so a strongly-indicated theme is never silently omitted.

Mirrors the faithfulness verifier, but checks for COMPLETENESS rather than correctness.
"""
from __future__ import annotations

import logging

from config import settings
from services.chart_signatures import ChartSignature
from utils.llm_client import get_llm_client

logger = logging.getLogger(__name__)

# Each signature label carries a UNIQUE fragment (e.g. only the marriage label contains
# "marriage", only the delayed-success label contains "perseverance"), so fragment→keywords
# never collides — important because the marriage label also contains the word "delay".
_THEME_RULES: dict[str, set[str]] = {
    "wealth": {"wealth", "rich", "afflu", "prosper", "money", "financ", "abundan", "fortune"},
    "struggle": {"struggle", "hardship", "obstacle", "setback", "difficult", "adversit",
                 "resilien", "perseverance"},
    "perseverance": {"delay", "patien", "gradual", "matur", "slow", "eventual", "persever",
                     "later in life"},
    "spiritual": {"spiritual", "occult", "mystic", "inward", "meditat", "detach", "moksha",
                  "liberation", "seclus", "philosoph", "metaphys"},
    "marriage": {"marriage", "marri", "partner", "spouse", "relationship"},
    "eminence": {"authorit", "eminence", "prominen", "status", "leadership", "recogn",
                 "power", "fame", "public", "high position", "influen"},
    "intellect": {"intellect", "intelligen", "scholar", "learning", "knowledge", "analytic",
                  "sharp mind", "wisdom", "studious"},
    "constitution": {"health", "illness", "constitution", "vitality", "body", "wellbeing",
                     "physical", "energy levels"},
    "foreign": {"foreign", "abroad", "relocat", "overseas", "away from", "distant land",
                "settle elsewhere"},
    "adversity": {"adversit", "crisis", "reversal", "turnaround", "comeback", "rise through"},
}


def _keyset(label: str) -> set[str] | None:
    low = label.lower()
    for fragment, keywords in _THEME_RULES.items():
        if fragment in low:
            return keywords
    return None


def is_covered(text: str, signature: ChartSignature) -> bool:
    """True if the prose plausibly mentions the signature's theme (or theme is unmapped)."""
    keywords = _keyset(signature.label)
    if not keywords:
        return True  # no mapping → don't force a continuation for an unknown theme
    low = text.lower()
    return any(k in low for k in keywords)


def missing_signatures(text: str, signatures: list[ChartSignature]) -> list[ChartSignature]:
    """Signatures whose theme never surfaced in the narration."""
    return [s for s in signatures if not is_covered(text, s)]


def missing_verdict_poles(text: str, assessments: list) -> list[str]:
    """COMPLETENESS check for ordinary topic readings (the dominant case — life-overview
    already has the signature backstop, topic readings had none): when a verdict has BOTH
    real support and real affliction, the narration must mention at least one planet from
    EACH pole, else the LLM has flattened a mixed picture into one-sided comfort (or gloom).
    Returns plain-language notes describing each dropped pole."""
    notes: list[str] = []
    low = (text or "").lower()
    for a in assessments or []:
        if a is None:
            continue
        sup = getattr(a, "dominant_supporting", []) or []
        aff = getattr(a, "dominant_afflicting", []) or []
        if not sup or not aff:
            continue   # one-sided verdicts have nothing to balance
        sup_hit = any(w.planet.lower() in low for w in sup)
        aff_hit = any(w.planet.lower() in low for w in aff)
        if sup_hit and not aff_hit:
            factors = "; ".join(f"{w.planet} ({w.role}, {w.band})" for w in aff[:2])
            notes.append(
                f"For {a.topic}: the reading omitted the real challenge side — {factors}. "
                f"Key tension: {a.key_tension}"
            )
        elif aff_hit and not sup_hit:
            factors = "; ".join(f"{w.planet} ({w.role}, {w.band})" for w in sup[:2])
            notes.append(
                f"For {a.topic}: the reading omitted the real strength side — {factors}. "
                f"Key tension: {a.key_tension}"
            )
    return notes


_ADDENDUM_SYSTEM = (
    "You are continuing a Vedic astrology reading already shown to the user. In 2-4 sentences "
    "of plain, second-person language — NO headers, NO Sanskrit jargon — naturally continue "
    "the reading to bring out the strongly-indicated themes below that it has not yet covered. "
    "Do not repeat earlier points, do not restate the chart, do not announce that you are "
    "adding anything. Just continue the reading as flowing prose."
)


async def _run_addendum(user_content: str) -> str:
    """One addendum completion on the CHECKER model (its own quota bucket) with the narrator
    model as fallback — the completeness backstop must not die exactly when the narrator
    bucket is exhausted (which is when quality needs backstopping most)."""
    for model in (settings.openai_checker_model or settings.openai_classifier_model,
                  settings.openai_synthesis_model):
        try:
            kwargs = {"extra_body": {"reasoning_effort": settings.gpt_oss_reasoning_effort}} \
                if "gpt-oss" in model else {}
            resp = await get_llm_client().chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": _ADDENDUM_SYSTEM},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.5,
                max_tokens=320,
                **kwargs,
            )
            text = (resp.choices[0].message.content or "").strip()
            if text:
                return text
        except Exception:
            logger.warning("Coverage addendum failed on %s", model, exc_info=True)
    return ""


async def generate_addendum(missing: list[ChartSignature]) -> str:
    """Best-effort short continuation covering the dropped themes. Returns '' on any failure
    (the main reading already stands) — coverage is additive, never a hard dependency."""
    if not missing:
        return ""
    themes = "\n".join(f"- {s.label}: {'; '.join(s.evidence[:3])}" for s in missing)
    return await _run_addendum(f"Themes to weave in:\n{themes}")


async def generate_pole_addendum(notes: list[str], question: str) -> str:
    """Continuation restoring a dropped support/challenge pole of a topic verdict, anchored
    to the user's actual question so it connects instead of reading like an appendix."""
    if not notes:
        return ""
    body = "\n".join(f"- {n}" for n in notes)
    return await _run_addendum(
        f"The user asked: {question!r}\n"
        f"The reading so far presented only one side. Honestly and gently weave in the "
        f"missing side below (translate any planet references into plain language):\n{body}"
    )
