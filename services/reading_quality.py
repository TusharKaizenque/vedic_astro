"""
Deterministic reading-quality gates — no LLM required.

Cheap, objective checks a finished reading must pass. Used two ways:
  1. In CI (tests) against canned/eval readings, so a prompt or model change that starts
     leaking internal labels or spouting Barnum filler fails the build.
  2. In production (routers/chat.py) as per-turn telemetry: every issue is logged, so
     quality regressions show up in logs long before users complain.

These complement (not replace) the faithfulness verifier: faithfulness checks claims
against the chart; this checks the WRITING against the format contract.
"""
from __future__ import annotations

import re

# Internal block headers / field labels that must never leak into user-facing prose.
_LEAK_PATTERNS = [
    re.compile(r"\[(NATAL CHART|VERDICT|LIFE OUTCOME|LIFE OVERVIEW|SPOUSE PROFILE|"
               r"MARRIAGE TIMING|WEALTH TIMING|CAREER TIMING|REASONING REPORT|"
               r"TECHNICAL EVIDENCE|USER CONTEXT|ANSWER MODE|PLACEMENT FOCUS|REMEDIES|"
               r"DOUBLE TRANSIT|DASHA ANALYSIS|VERIFIED CHART FACTS)[^\]]*\]", re.I),
    re.compile(r"^\s*(Direction|Dominant factors|Dispositor chain|Key tension|"
               r"One-line verdict)\s*:", re.I | re.M),
    re.compile(r"\[(STRONG|likely|supporting|MOST LIKELY)\]"),
]

# Internal scoring vocabulary that must stay internal.
_INTERNAL_NUMBERS = re.compile(
    r"\bmargin\s+of?\s*[-0-9.]+|\b\d{1,3}\s*%\s*grounded|\bscore[d]?\s+[-0-9.]+\b|"
    r"\bconfidence\s*[:=]\s*[0-9.]+", re.I)

# Barnum/horoscope-column filler that fits anyone — the anti-generic contract.
_BARNUM = [
    "you are hardworking and face ups and downs",
    "life has its ups and downs",
    "be aware of challenges",
    "good things will come with patience",
    "every cloud has a silver lining",
    "success comes to those who work hard",
    "stay positive and keep working",
]

_SECTION1 = "**In plain language**"
_SECTION2 = "**The astrology behind this**"

# Em dash and horizontal bar read as a "pause" — become a comma. En dash, figure dash
# and non-breaking hyphen are joiners — become a plain hyphen. (Fallback models emit the
# whole unicode dash family, e.g. U+2011 in "inward‑seeking".)
_PAUSE_DASHES = re.compile(r"\s*[—―]\s*")     # — ―
_JOIN_DASHES = re.compile(r"[‐‑‒–−]")  # ‐ ‑ ‒ – −
# Exotic spaces render as '?' or tofu in many clients (the gpt-oss fallback emits
# U+202F narrow no-break between month and year, e.g. "May 2031") — plain space.
_ODD_SPACES = re.compile("[     ]")


def sanitize_style(text: str) -> str:
    """Deterministic style enforcement on model OUTPUT. The narrator sees em dashes all
    over its internal evidence blocks and imitates them regardless of the style rule —
    guaranteeing the contract in code beats asking nicely. Safe to apply per streamed
    chunk (each target is a single character, so it can never split across chunks)."""
    if not text:
        return text
    text = _PAUSE_DASHES.sub(", ", text)
    text = _JOIN_DASHES.sub("-", text)
    return _ODD_SPACES.sub(" ", text)


def quality_issues(text: str, *, full_reading: bool = True,
                   timing_expected: bool = False) -> list[str]:
    """Return a list of objective quality violations ([] = clean)."""
    issues: list[str] = []
    if not text or not text.strip():
        return ["empty reading"]

    for rx in _LEAK_PATTERNS:
        m = rx.search(text)
        if m:
            issues.append(f"internal label leaked: {m.group(0)[:60]!r}")
            break
    if _INTERNAL_NUMBERS.search(text):
        issues.append("internal scoring numbers leaked (margin/score/% grounded)")

    low = text.lower()
    for phrase in _BARNUM:
        if phrase in low:
            issues.append(f"Barnum filler present: {phrase!r}")
            break

    # Style contract: the user explicitly banned em dashes in readings.
    em_dashes = text.count("—")
    if em_dashes > 2:
        issues.append(f"em-dash overuse: {em_dashes} occurrences (style contract: none)")

    if full_reading:
        # Timing readings deliberately open with the dated answer instead of the
        # section-1 header (the window IS the plain-language lead); only the technical
        # header is required there.
        if _SECTION1 not in text and not timing_expected:
            issues.append("missing '**In plain language**' section header")
        if _SECTION2 not in text:
            issues.append("missing '**The astrology behind this**' section header")
        # Jargon must stay out of the plain section (planet names belong to section 2).
        if _SECTION1 in text and _SECTION2 in text:
            plain = text.split(_SECTION1, 1)[1].split(_SECTION2, 1)[0]
            planets = re.findall(
                r"\b(Sun|Moon|Mars|Mercury|Jupiter|Venus|Saturn|Rahu|Ketu)\b", plain)
            if len(planets) > 2:   # tolerate a stray mention; flag systematic jargon
                issues.append(
                    f"plain-language section contains planet jargon: {sorted(set(planets))}")

    if timing_expected:
        # A timing answer must contain at least one month-year or year reference.
        if not re.search(r"\b(20\d{2})\b", text):
            issues.append("timing question answered with no dated window")
    return issues
