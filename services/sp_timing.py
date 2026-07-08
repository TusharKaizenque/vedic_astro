"""
SP Mode — the Shukla-Pal Event Occurrence Probability method (opt-in toggle).

Source: "A Simple Approach to Demystify Timing of Events in Vedic Astrology"
(Richa Shukla & Ranjan Pal). A two-stage deterministic score:

  Step 1 — DASHA PROMISE (x, 0-4 points) on the D1 chart, per MD/AD window:
    1pt  50%+ of the event houses associate with the MD or AD lord
    1pt  any bhavat-bhavam house of the event houses associates with a dasha lord
    1pt  the lagna lord associates with an event house (natal, window-independent)
    1pt  a natural karaka of the event links to a dasha lord (PACE-style link)

  Step 2 — TRANSIT PROMISE (y, 0-11 points) per month, from BOTH the lagna and
  the Chandra lagna, using the global sign-level transit calendar:
    0-2  MD lord transits event houses / their bhavat bhavams (1 per lagna)
    0-2  AD lord likewise
    0-1  lagna lord transits any event house
    0-2  the karaka likewise
    0-4  classical DOUBLE TRANSIT: Jupiter AND Saturn each occupy/aspect an event
         house sign or its lord's natal sign (2 from lagna, 2 from Chandra lagna)

  Step 3 — EOC(%) = (x/4)^0.65 * (y/11)^0.35 * 100.  EOC > 65 => event likely.

Everything here is arithmetic over data we already hold: the Prokerala-stored dasha
tree (never local Vimshottari math) and the Mongo-cached monthly sign calendar
(30 credits per month ONCE ever, shared by all users). The LLM only narrates the
scores; it computes nothing.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

from models.chart import NormalizedChart
from services import transit_calendar
from services.rule_engine.aspect_engine import SPECIAL_ASPECTS
from services.topic_timing import iter_windows
from utils.astro_constants import (
    SIGN_RULERS, TOPIC_HOUSE_MAP, TOPIC_PLANET_MAP, ZODIAC_SIGNS,
)

logger = logging.getLogger(__name__)

_DEFAULT_ASPECTS = [7]
_JUP_DRISHTI = (0, 4, 6, 8)     # sign offsets: 1st, 5th, 7th, 9th
_SAT_DRISHTI = (0, 2, 6, 9)     # 1st, 3rd, 7th, 10th

# Message-level toggle: "sp mode", "[sp]" or a leading "sp:" anywhere in the question.
_SP_TRIGGER = re.compile(r"\bsp\s*mode\b|\[sp\]|^\s*sp\s*:", re.IGNORECASE)

_EOC_THRESHOLD = 65.0


def is_sp_request(message: str) -> bool:
    return bool(_SP_TRIGGER.search(message or ""))


def strip_sp_trigger(message: str) -> str:
    """Remove the toggle token so the classifier/narrator never sees it as content."""
    return _SP_TRIGGER.sub(" ", message or "").strip() or message


def _ord(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _bb(house: int) -> int:
    """Bhavat bhavam — the house as far from itself as it is from the lagna
    (e.g. the 5th is the bhavat bhavam of the 9th's 9th ... bb(9) = 5)."""
    return ((2 * (house - 1)) % 12) + 1


def eoc(x: int, y: int) -> float:
    """Event Occurrence Chance: dasha promise weighted 65%, transit promise 35%."""
    if x <= 0 or y <= 0:
        return 0.0
    return round(((x / 4) ** 0.65) * ((y / 11) ** 0.35) * 100, 1)


# --------------------------------------------------------------------------- natal (D1)

def _natal_assoc(chart: NormalizedChart, rules, planet: str, house: int) -> str:
    """Does `planet` associate with `house` natally? Returns the association kind
    ('lords'/'occupies'/'aspects') or '' — lordship, occupation, or graha drishti."""
    if not planet:
        return ""
    if rules.house_lords.get(house) == planet:
        return "lords"
    pos = chart.planets.get(planet)
    if pos is not None and pos.house == house:
        return "occupies"
    if house in (rules.aspects_by_planet or {}).get(planet, []):
        return "aspects"
    return ""


def _planets_linked(chart: NormalizedChart, rules, a: str, b: str) -> str:
    """PACE-style link between two planets: identity, conjunction (same house),
    aspect on each other's house (either direction), or sign exchange."""
    if not a or not b:
        return ""
    if a == b:
        return "is itself the dasha lord"
    pa, pb = chart.planets.get(a), chart.planets.get(b)
    if not pa or not pb:
        return ""
    if pa.house == pb.house:
        return "conjunct"
    aspects = rules.aspects_by_planet or {}
    if pb.house in aspects.get(a, []) or pa.house in aspects.get(b, []):
        return "in mutual aspect contact"
    if SIGN_RULERS.get(pa.sign) == b and SIGN_RULERS.get(pb.sign) == a:
        return "in sign exchange"
    return ""


def sp_dasha_promise(
    chart: NormalizedChart, rules, topic: str, md_lord: str, ad_lord: str
) -> tuple[int, list[str]]:
    """Step 1: score the MD/AD pair's natal promise for the event (0-4)."""
    houses = TOPIC_HOUSE_MAP.get(topic, [])
    karakas = TOPIC_PLANET_MAP.get(topic, [])
    if not houses:
        return 0, []
    points, reasons = 0, []

    # R1 — event houses associate with the dasha lords (50%+ of them).
    hit = [h for h in houses
           if _natal_assoc(chart, rules, md_lord, h) or _natal_assoc(chart, rules, ad_lord, h)]
    if len(hit) * 2 >= len(houses):
        points += 1
        reasons.append("dasha lords touch " + ", ".join(_ord(h) for h in hit)
                       + f" of the event houses ({len(hit)}/{len(houses)})")

    # R2 — bhavat bhavam ("storeroom") houses associate with a dasha lord.
    bb_hit = sorted({_bb(h) for h in houses
                     if _natal_assoc(chart, rules, md_lord, _bb(h))
                     or _natal_assoc(chart, rules, ad_lord, _bb(h))})
    if bb_hit:
        points += 1
        reasons.append("bhavat bhavam link via the "
                       + ", ".join(_ord(h) for h in bb_hit))

    # R3 — the lagna lord connects to the event houses (natal; the self must engage).
    lagna_lord = rules.house_lords.get(1, "")
    ll_hit = [h for h in houses if _natal_assoc(chart, rules, lagna_lord, h)]
    if ll_hit:
        points += 1
        reasons.append(f"lagna lord {lagna_lord} engages the "
                       + ", ".join(_ord(h) for h in ll_hit))

    # R4 — a natural karaka links with a dasha lord.
    for k in karakas:
        for lord in (ad_lord, md_lord):
            link = _planets_linked(chart, rules, k, lord)
            if link:
                points += 1
                reasons.append(f"karaka {k} {link} with {lord}"
                               if "itself" not in link else f"karaka {k} {link}")
                break
        else:
            continue
        break

    return points, reasons


# ------------------------------------------------------------------------- transit (y)

def _touched_houses(sign: str, ref_idx: int, planet: str) -> set[int]:
    """Houses (from a reference lagna) that a transiting planet occupies or aspects,
    whole-sign, using each planet's classical special drishti."""
    if sign not in ZODIAC_SIGNS:
        return set()
    tr_house = ((ZODIAC_SIGNS.index(sign) - ref_idx) % 12) + 1
    offsets = SPECIAL_ASPECTS.get(planet, _DEFAULT_ASPECTS)
    return {tr_house} | {((tr_house - 1 + off - 1) % 12) + 1 for off in offsets}


def _hits(touched: set[int], houses: list[int]) -> list[int]:
    """Event houses hit directly or through their bhavat bhavam."""
    return [h for h in houses if h in touched or _bb(h) in touched]


def _double_transit_pts(
    chart: NormalizedChart, positions: dict[str, str], houses: list[int], ref_idx: int
) -> bool:
    """Classical double transit from one reference lagna: Jupiter AND Saturn each
    occupy/aspect (sign-level drishti) an event-house sign or its lord's natal sign."""
    targets: set[int] = set()
    for h in houses:
        sign_idx = (ref_idx + h - 1) % 12
        targets.add(sign_idx)
        lord_pos = chart.planets.get(SIGN_RULERS.get(ZODIAC_SIGNS[sign_idx], ""))
        if lord_pos and lord_pos.sign in ZODIAC_SIGNS:
            targets.add(ZODIAC_SIGNS.index(lord_pos.sign))

    def _touches(planet: str, drishti: tuple[int, ...]) -> bool:
        sign = positions.get(planet, "")
        if sign not in ZODIAC_SIGNS:
            return False
        idx = ZODIAC_SIGNS.index(sign)
        return any((idx + off) % 12 in targets for off in drishti)

    return _touches("Jupiter", _JUP_DRISHTI) and _touches("Saturn", _SAT_DRISHTI)


def sp_transit_promise(
    chart: NormalizedChart,
    positions: dict[str, str],
    topic: str,
    md_lord: str,
    ad_lord: str,
    lagna_lord: str,
) -> tuple[int, list[str]]:
    """Step 2: score one month's transits (0-11) from lagna AND Chandra lagna."""
    houses = TOPIC_HOUSE_MAP.get(topic, [])
    karakas = TOPIC_PLANET_MAP.get(topic, [])
    karaka = karakas[0] if karakas else ""
    if not houses or chart.lagna_sign not in ZODIAC_SIGNS \
            or chart.moon_sign not in ZODIAC_SIGNS:
        return 0, []
    lagna_idx = ZODIAC_SIGNS.index(chart.lagna_sign)
    moon_idx = ZODIAC_SIGNS.index(chart.moon_sign)
    points, reasons = 0, []

    def _score_both(planet: str) -> int:
        """1 point per reference lagna where the planet hits 50%+ of event houses."""
        p = 0
        for ref in (lagna_idx, moon_idx):
            hit = _hits(_touched_houses(positions.get(planet, ""), ref, planet), houses)
            if len(hit) * 2 >= len(houses):
                p += 1
        return p

    for label, planet, cap in (("MD lord", md_lord, 2), ("AD lord", ad_lord, 2)):
        p = min(_score_both(planet), cap)
        if p:
            points += p
            reasons.append(f"{label} {planet} transits the event houses ({p})")

    # Lagna lord: ANY event-house contact from either reference (max 1).
    ll_touch = any(
        _hits(_touched_houses(positions.get(lagna_lord, ""), ref, lagna_lord), houses)
        for ref in (lagna_idx, moon_idx)
    ) if lagna_lord else False
    if ll_touch:
        points += 1
        reasons.append(f"lagna lord {lagna_lord} transits an event house (1)")

    if karaka:
        p = min(_score_both(karaka), 2)
        if p:
            points += p
            reasons.append(f"karaka {karaka} transits the event houses ({p})")

    # Double transit — 2 points per reference lagna where BOTH Jupiter and Saturn apply.
    dt = 0
    if _double_transit_pts(chart, positions, houses, lagna_idx):
        dt += 2
    if _double_transit_pts(chart, positions, houses, moon_idx):
        dt += 2
    if dt:
        points += dt
        reasons.append(f"Jupiter+Saturn double transit on the event houses/lords ({dt})")

    return points, reasons


# ------------------------------------------------------------------------ orchestration

@dataclass
class SPMonth:
    month: str                       # YYYY-MM
    transit_points: int              # y, 0-11
    eoc_pct: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class SPWindow:
    md_lord: str
    ad_lord: str
    start: datetime | None
    end: datetime | None
    dasha_points: int                # x, 0-4
    dasha_reasons: list[str]
    max_eoc_pct: float               # ceiling with a perfect transit month (y=11)
    months: list[SPMonth] = field(default_factory=list)
    months_checked: int = 0


@dataclass
class SPResult:
    topic: str
    houses: list[int]
    karaka: str
    windows: list[SPWindow]


def _horizon_end(now: datetime, months: int) -> datetime:
    y = now.year + (now.month - 1 + months) // 12
    m = (now.month - 1 + months) % 12 + 1
    return now.replace(year=y, month=m, day=1)


async def build_sp_timing(
    chart: NormalizedChart,
    rules,
    topic: str,
    now: datetime,
    horizon_years: int = 12,
    max_windows: int = 3,
    max_months_per_window: int = 18,
) -> SPResult | None:
    """Score every future MD/AD window's dasha promise, then transit-score the months
    inside the strongest windows from the cached global sign calendar. Months beyond
    the transit horizon (or not yet cached and past the per-request fetch cap) are
    simply reported as unchecked — never guessed."""
    if topic not in TOPIC_HOUSE_MAP:
        return None
    horizon = now.replace(year=now.year + horizon_years)
    candidates: list[SPWindow] = []
    for md_lord, ad_lord, start, end, _pratys in iter_windows(chart):
        if not end or end < now or (start and start > horizon):
            continue
        x, reasons = sp_dasha_promise(chart, rules, topic, md_lord, ad_lord)
        if x <= 0:
            continue
        candidates.append(SPWindow(md_lord, ad_lord, start, end, x, reasons, eoc(x, 11)))
    # Strongest promise first; ties resolve to the earlier window.
    candidates.sort(key=lambda w: (-w.dasha_points, w.start or now))
    top = candidates[:max_windows]

    # One combined calendar read for all windows (respects the global fetch cap).
    transit_end = _horizon_end(now, transit_calendar._MAX_HORIZON_MONTHS)
    window_months: dict[int, list[str]] = {}
    for i, w in enumerate(top):
        s = max(w.start or now, now)
        e = min(w.end or s, transit_end)
        if s > transit_end or e < s:
            continue
        window_months[i] = transit_calendar.month_range(s, e, cap=max_months_per_window)
    all_months = sorted({m for ms in window_months.values() for m in ms})
    calendar = await transit_calendar.sign_calendar(all_months) if all_months else {}

    lagna_lord = rules.house_lords.get(1, "")
    for i, w in enumerate(top):
        scored: list[SPMonth] = []
        for m in window_months.get(i, []):
            positions = calendar.get(m)
            if not positions:
                continue
            y, t_reasons = sp_transit_promise(
                chart, positions, topic, w.md_lord, w.ad_lord, lagna_lord
            )
            scored.append(SPMonth(m, y, eoc(w.dasha_points, y), t_reasons))
        w.months_checked = len(scored)
        scored.sort(key=lambda sm: (-sm.eoc_pct, sm.month))
        w.months = scored[:4]

    karakas = TOPIC_PLANET_MAP.get(topic, [])
    return SPResult(topic, TOPIC_HOUSE_MAP[topic], karakas[0] if karakas else "", top)


def _fmt_month(key: str) -> str:
    return datetime(int(key[:4]), int(key[5:7]), 1).strftime("%b %Y")


def _fmt_range(start: datetime | None, end: datetime | None) -> str:
    sd = start.strftime("%b %Y") if start else "start unknown"
    ed = end.strftime("%b %Y") if end else "end unknown"
    return f"{sd} to {ed}"


def format_sp_for_prompt(result: SPResult | None) -> str:
    """Prompt block: windows ranked by dasha promise, each with its EOC-scored peak
    months. The narrator presents the numbers; it never recomputes them."""
    if result is None or not result.windows:
        return ""
    lines = [
        f"[SP TIMING — Shukla-Pal Event Occurrence Chance for {result.topic}; fully "
        "deterministic. Dasha promise x/4 (65% weight) times transit promise y/11 "
        f"(35% weight) gives EOC%. EOC above {_EOC_THRESHOLD:.0f}% means the event is "
        "LIKELY that month; 50 to 65% is moderate; below 50% is weak. Present the "
        "highest-EOC month(s) as the strongest timing, with the window they sit in. "
        "Quote the EOC percentage explicitly — the user asked for this scoring mode.]"
    ]
    for w in result.windows:
        head = (f"- {_fmt_range(w.start, w.end)} ({w.md_lord} MD / {w.ad_lord} AD): "
                f"dasha promise {w.dasha_points}/4"
                + (f" — {'; '.join(w.dasha_reasons)}" if w.dasha_reasons else ""))
        lines.append(head + f". Best possible EOC in this window: {w.max_eoc_pct}%.")
        if w.months:
            best = [f"{_fmt_month(m.month)}: EOC {m.eoc_pct}% (transit {m.transit_points}/11"
                    + (f" — {'; '.join(m.reasons)}" if m.reasons else "") + ")"
                    for m in w.months]
            lines.append("    Peak months of the " + str(w.months_checked)
                         + " checked: " + " | ".join(best))
        elif w.months_checked == 0:
            lines.append("    (No transit-calendar coverage for these months yet — "
                         "present the dasha window alone, without naming a month.)")
    return "\n".join(lines)
