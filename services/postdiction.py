"""
Postdiction onboarding — the trust ritual, and the seed of the accuracy corpus.

A human Jyotishi opens by naming what ALREADY happened: "your 2014–2016 period should
have brought a relocation — did it?" A confirmed postdiction builds more trust than any
future promise, and a denied one is diagnostic (possible birth-time error → hedge fine
timing). This module derives 2–3 confident PAST-period statements purely from the stored
Prokerala dasha tree + the shared significator machinery — zero API calls.

Selection: past MD/AD windows in adulthood where BOTH lords are core significators of a
major life topic (the same strict test the timing engines use), most recent first, one
per topic. Each is phrased as an event-class + window, never a specific event guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from models.chart import NormalizedChart
from services.rule_engine.engine import RuleEngineResult
from services.topic_timing import generic_significators, iter_windows

# Event-class phrasing per topic — concrete enough to be checkable, broad enough to be fair.
_EVENT_CLASSES: dict[str, str] = {
    "career": "a significant career development — a new role, a rise in responsibility, "
              "or a clear change of professional direction",
    "marriage": "a serious relationship or marriage-related development",
    "foreign": "a relocation, a long journey, or a move away from your place of birth",
    "wealth": "a notable improvement in finances or a significant gain",
    "education": "an important academic milestone or a new course of study",
}
_MIN_ADULT_AGE_YEARS = 16


@dataclass
class Postdiction:
    topic: str
    start: datetime
    end: datetime
    statement: str          # full user-facing sentence (without the question)


def build_postdictions(
    chart: NormalizedChart, rules: RuleEngineResult, now: datetime, limit: int = 3
) -> list[Postdiction]:
    try:
        birth_year = int(str(chart.birth_data.date)[:4])
    except (ValueError, TypeError):
        return []
    adult_from = datetime(birth_year + _MIN_ADULT_AGE_YEARS, 1, 1, tzinfo=timezone.utc)

    out: list[Postdiction] = []
    used_topics: set[str] = set()
    for topic, event_class in _EVENT_CLASSES.items():
        sig = generic_significators(chart, rules, topic)
        best: tuple | None = None
        for md_lord, ad_lord, start, end, _pratys in iter_windows(chart):
            if not start or not end or end >= now or start < adult_from:
                continue
            # STRICT double-significator test — postdictions must be the chart's loudest
            # past signals, or a miss says nothing about the birth time.
            if ad_lord not in sig or md_lord not in sig:
                continue
            if best is None or start > best[2]:      # most recent qualifying window
                best = (md_lord, ad_lord, start, end)
        if best is None:
            continue
        md_lord, ad_lord, start, end = best
        statement = (
            f"Between {start:%b %Y} and {end:%b %Y} (your {md_lord}–{ad_lord} period), "
            f"the chart strongly indicates {event_class}"
        )
        out.append(Postdiction(topic=topic, start=start, end=end, statement=statement))
        used_topics.add(topic)
        if len(out) >= limit:
            break
    return out


def format_postdictions_for_prompt(postdictions: list[Postdiction]) -> str:
    if not postdictions:
        return ""
    lines = [
        "[POSTDICTION ONBOARDING — this is this person's FIRST consultation. After fully "
        "answering their question, close the reading by naming ONE of the past-period "
        "indications below (the first one) conversationally and asking whether it happened "
        "— e.g. \"Looking back, ... — did something like that happen for you around then? "
        "Knowing this helps me sharpen your timing.\" Ask about ONE only; do not list them "
        "all; keep it to two sentences.]",
    ]
    lines.extend(f"  - {p.statement}." for p in postdictions)
    return "\n".join(lines)


# --- Outcome capture: did the user confirm or deny the asked postdiction? --------------
_CONFIRM_RE = re.compile(
    r"\b(yes|yeah|yep|correct|true|exactly|that happened|it did|indeed|spot on|"
    r"you're right|that's right)\b", re.IGNORECASE)
_DENY_RE = re.compile(
    r"\b(no\b|nope|never|didn'?t|did not|nothing like that|not really|wrong|"
    r"that did not happen|that didn'?t happen)", re.IGNORECASE)


def detect_outcome(message: str) -> str | None:
    """'confirmed' / 'denied' when the message is plausibly answering a yes/no
    postdiction question; None when it clearly isn't (long new questions)."""
    m = (message or "").strip()
    if not m or len(m.split()) > 25:      # a long new question, not an answer
        return None
    deny = bool(_DENY_RE.search(m))
    confirm = bool(_CONFIRM_RE.search(m))
    if deny and not confirm:
        return "denied"
    if confirm and not deny:
        return "confirmed"
    return None
