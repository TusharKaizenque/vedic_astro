"""
Topic Timing Core — the generalized WHEN engine.

Classical trigger hierarchy (BPHS; K.N. Rao): the Mahadasha sets the stage, the
Antardasha is the trigger, and the PRATYANTARDASHA times the event to weeks–months.
Prokerala's stored dasha tree carries all three levels (chart.raw_prokerala_response
["dasha_periods"] -> antardasha -> pratyantardasha), so month-level windows cost zero
API calls and zero local dasha math.

Every topic timing engine (marriage / wealth / career / children / education / ...)
shares this core: it supplies a significator dict {planet -> reason}, and the core
scores every future MD/AD window, weights the ANTAR lord by its actual condition in
this chart (strength band, dignity, dusthana placement — two people with the same
windows get different rankings), and drills into the pratyantar level of qualifying
windows for the month-level candidates.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from models.chart import NormalizedChart
from services.rule_engine.engine import RuleEngineResult
from utils.astro_constants import (
    DUSTHANA_HOUSES, SIGN_RULERS, TOPIC_HOUSE_MAP, TOPIC_PLANET_MAP, ZODIAC_SIGNS,
)

logger = logging.getLogger(__name__)


@dataclass
class PratyHit:
    lord: str
    start: datetime | None
    end: datetime | None
    reason: str


@dataclass
class TimingWindow:
    maha_lord: str
    antar_lord: str
    start: datetime | None
    end: datetime | None
    score: float
    activators: list[str] = field(default_factory=list)
    flavor: str = ""
    praty_hits: list[PratyHit] = field(default_factory=list)


def parse_dasha_dt(value) -> datetime | None:
    """Tolerant ISO parse for Prokerala dasha dates: handles 'Z' suffix (unparseable by
    fromisoformat before 3.11) and naive datetimes (uncomparable with aware `now`).
    Both formats occur live — a silent parse failure here used to drop EVERY timing
    window, and a naive result crashed the whole chat request."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def iter_windows(chart: NormalizedChart):
    """Yield (md_lord, ad_lord, start, end, praty_list) from the stored Prokerala tree."""
    raw = chart.raw_prokerala_response or {}
    data = raw.get("data", raw)
    for md in data.get("dasha_periods", []) or []:
        md_lord = str(md.get("name", ""))
        for ad in md.get("antardasha", []) or []:
            yield (
                md_lord,
                str(ad.get("name", "")),
                parse_dasha_dt(ad.get("start", "")),
                parse_dasha_dt(ad.get("end", "")),
                ad.get("pratyantardasha", []) or [],
            )


def _ord(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def generic_significators(
    chart: NormalizedChart, rules: RuleEngineResult, topic: str
) -> dict[str, str]:
    """Default significator set for any TOPIC_HOUSE_MAP topic: lords of the topic houses,
    karakas, the main lord's dispositor, and occupants/aspectors of the MAIN house.
    Bespoke engines (marriage) extend this with their own significators (Darakaraka...)."""
    sig: dict[str, str] = {}
    houses = TOPIC_HOUSE_MAP.get(topic, [])
    karakas = TOPIC_PLANET_MAP.get(topic, [])
    lagna_idx = ZODIAC_SIGNS.index(chart.lagna_sign) if chart.lagna_sign in ZODIAC_SIGNS else 0

    def lord(h: int) -> str:
        return SIGN_RULERS.get(ZODIAC_SIGNS[(lagna_idx + h - 1) % 12], "")

    main = houses[0] if houses else 1
    for h in houses:
        ll = lord(h)
        if ll:
            sig.setdefault(ll, f"the {_ord(h)} lord")
    for k in karakas:
        sig.setdefault(k, f"{k}, a natural karaka of {topic}")
    main_lord_pos = chart.planets.get(lord(main))
    if main_lord_pos:
        disp = SIGN_RULERS.get(main_lord_pos.sign, "")
        if disp:
            sig.setdefault(disp, f"the dispositor of the {_ord(main)} lord")
    for n, p in chart.planets.items():
        if p.house == main:
            sig.setdefault(n, f"a planet occupying the {_ord(main)} house")
    for p in rules.planets_aspecting_house.get(main, []):
        sig.setdefault(p, f"a planet aspecting the {_ord(main)} house")
    return sig


def _condition_multiplier(planet: str, chart: NormalizedChart, rules, strengths) -> float:
    """How fit is this dasha lord to DELIVER in this chart? An exalted 7th-lord Venus
    period must not rank the same as a combust, debilitated, 12th-house Venus period —
    that indistinguishability was a core generic-timing driver."""
    mult = 1.0
    st = (strengths or {}).get(planet)
    if st is not None:
        mult *= 0.7 + 0.6 * max(0.0, min(1.0, st.relative))   # 0.7 .. 1.3
    dignity = (rules.planet_strengths or {}).get(planet, "") if rules else ""
    strong = any(d in dignity for d in ("exalted", "moolatrikona", "own sign"))
    if "debilitated" in dignity and not strong:
        mult *= 0.75
    if "combust" in dignity and not strong:
        mult *= 0.85
    pos = chart.planets.get(planet)
    if pos is not None and pos.house in DUSTHANA_HOUSES and not strong:
        mult *= 0.85
    return mult


def build_topic_timing(
    chart: NormalizedChart,
    rules: RuleEngineResult,
    significators: dict[str, str],
    now: datetime,
    horizon_years: int = 22,
    strengths: dict | None = None,
    flavor_fn=None,
) -> list[TimingWindow]:
    """Score every future MD/AD window by its significator load, weighted by the antar
    lord's real condition, and attach pratyantar-level month windows where the praty lord
    is itself a significator (the classical event-trigger)."""
    horizon = now.replace(year=now.year + horizon_years)
    out: list[TimingWindow] = []
    for md_lord, ad_lord, start, end, pratys in iter_windows(chart):
        if not end or end < now or (start and start > horizon):
            continue
        score, acts = 0.0, []
        if ad_lord in significators:
            score += 2.0
            acts.append(f"{ad_lord} antardasha — {significators[ad_lord]}")
        if md_lord in significators:
            score += 1.0
            acts.append(f"{md_lord} mahadasha — {significators[md_lord]}")
        if score <= 0:
            continue
        # The ANTAR lord is the trigger — its condition scales the whole window.
        score = round(score * _condition_multiplier(ad_lord, chart, rules, strengths), 2)
        praty_hits: list[PratyHit] = []
        for pr in pratys:
            pr_lord = str(pr.get("name", ""))
            if pr_lord not in significators or pr_lord == ad_lord:
                continue
            pr_start = parse_dasha_dt(pr.get("start", ""))
            pr_end = parse_dasha_dt(pr.get("end", ""))
            if not pr_end or pr_end < now:
                continue
            praty_hits.append(PratyHit(pr_lord, pr_start, pr_end, significators[pr_lord]))
        out.append(TimingWindow(
            md_lord, ad_lord, start, end, score, acts,
            flavor_fn(md_lord, ad_lord) if flavor_fn else "", praty_hits,
        ))
    out.sort(key=lambda w: w.start or now)
    return out


def _fmt_range(start: datetime | None, end: datetime | None) -> str:
    # "to", not a dash: the narrator mirrors the blocks' formatting, and the user-facing
    # style contract bans dash-joined ranges.
    sd = start.strftime("%b %Y") if start else "start unknown"
    ed = end.strftime("%b %Y") if end else "end unknown"
    return f"{sd} to {ed}"


def format_topic_timing_for_prompt(
    windows: list[TimingWindow],
    now: datetime,
    header: str,
    confirmation_note: str = "",
) -> str:
    """Best window FIRST (highest score; ties -> earliest), then the next chronological
    candidates. The old first-four-chronological selection could silently drop the single
    strongest window of the next decade."""
    if not windows:
        return ""
    strong = [w for w in windows if w.score >= 2.0] or windows
    best = max(strong, key=lambda w: (w.score, -(w.start or now).timestamp()))
    rest = [w for w in strong if w is not best][:3]
    lines = [header]

    def _line(w: TimingWindow, tag: str) -> str:
        txt = (f"- {_fmt_range(w.start, w.end)} ({w.maha_lord} MD / {w.antar_lord} AD) "
               f"[{tag}]: " + "; ".join(w.activators)
               + (f". {w.flavor}." if w.flavor else "."))
        if w.praty_hits:
            subs = "; ".join(
                f"{_fmt_range(p.start, p.end)} ({p.lord} pratyantardasha — {p.reason})"
                for p in w.praty_hits[:3]
            )
            txt += f"\n    Month-level triggers within this window: {subs}"
        return txt

    lines.append(_line(best, "MOST LIKELY"))
    for w in rest:
        tag = "STRONG" if w.score >= 3 else "likely" if w.score >= 2 else "supporting"
        lines.append(_line(w, tag))
    if confirmation_note:
        lines.append(confirmation_note)
    return "\n".join(lines)
