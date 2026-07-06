"""
Career Timing Engine — WHEN career events fructify, from the dasha of karma significators.

Orthogonal to the career VERDICT (which judges "how strong/favourable"): this answers a
different question — the periods of career change, rise, recognition or a new role — so it
confirms and extends rather than re-judging. Classical significators of karma timing: the
10th lord, the Jaimini Amatyakaraka (career co-significator), Sun (authority/rajya) and
Saturn (karma) as karakas, the 6th lord (service/employment), the 11th lord (gains/
promotion), the dispositor of the 10th lord, the 10th lord from the Moon, and planets in/
aspecting the 10th. The antardasha is the trigger.

Reads Prokerala's OWN stored dasha tree (no API call, no local dasha math).
"""
from __future__ import annotations

from datetime import datetime

from models.chart import NormalizedChart
from services.rule_engine.engine import RuleEngineResult
from services.topic_timing import (
    TimingWindow, build_topic_timing, format_topic_timing_for_prompt,
)
from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS
from utils.jaimini import amatyakaraka


def _ord(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def career_significators(chart: NormalizedChart, rules: RuleEngineResult) -> dict[str, str]:
    sig: dict[str, str] = {}
    lagna_idx = ZODIAC_SIGNS.index(chart.lagna_sign) if chart.lagna_sign in ZODIAC_SIGNS else 0

    def lord(h: int) -> str:
        return SIGN_RULERS.get(ZODIAC_SIGNS[(lagna_idx + h - 1) % 12], "")

    l10, l6, l11 = lord(10), lord(6), lord(11)
    if l10:
        sig[l10] = "the 10th lord (career & karma)"
    sig.setdefault("Sun", "Sun, the karaka of authority & status")
    sig.setdefault("Saturn", "Saturn, the karaka of karma & sustained work")
    amk = amatyakaraka(chart)
    if amk:
        sig.setdefault(amk, "the Amatyakaraka (Jaimini significator of career)")
    if l11:
        sig.setdefault(l11, "the 11th lord (gains & promotion)")
    if l6:
        sig.setdefault(l6, "the 6th lord (service & employment)")
    # Dispositor of the 10th lord.
    p10 = chart.planets.get(l10)
    if p10:
        disp = SIGN_RULERS.get(p10.sign, "")
        if disp:
            sig.setdefault(disp, "the dispositor of the 10th lord")
    # 10th lord from the Moon.
    moon = chart.planets.get("Moon")
    if moon and moon.sign in ZODIAC_SIGNS:
        midx = ZODIAC_SIGNS.index(moon.sign)
        l10m = SIGN_RULERS.get(ZODIAC_SIGNS[(midx + 9) % 12], "")
        if l10m:
            sig.setdefault(l10m, "the 10th lord from the Moon")
    # Planets in / aspecting the 10th.
    for n, p in chart.planets.items():
        if p.house == 10:
            sig.setdefault(n, "a planet in the 10th house of career")
    for p in rules.planets_aspecting_house.get(10, []):
        sig.setdefault(p, "a planet aspecting the 10th house of career")
    return sig


def _flavor(maha_lord: str, antar_lord: str) -> str:
    lords = {maha_lord, antar_lord}
    notes = []
    if "Jupiter" in lords:
        notes.append("growth, promotion or recognition")
    if "Saturn" in lords:
        notes.append("a step up earned through hard work, or a restructuring")
    if "Rahu" in lords:
        notes.append("a sudden change, foreign opportunity or unconventional move")
    if "Sun" in lords:
        notes.append("authority, status or a leadership/government role")
    if "Mercury" in lords:
        notes.append("business, commerce or communication-based work")
    if "Mars" in lords:
        notes.append("a bold move, competition or a technical/leadership push")
    return "; ".join(notes)


def build_career_timing(
    chart: NormalizedChart, rules: RuleEngineResult, now: datetime,
    horizon_years: int = 22, strengths: dict | None = None,
) -> list[TimingWindow]:
    sig = career_significators(chart, rules)
    return build_topic_timing(chart, rules, sig, now, horizon_years, strengths, flavor_fn=_flavor)


def format_career_timing_for_prompt(windows: list[TimingWindow], now: datetime) -> str:
    header = (
        "[CAREER TIMING — the dasha periods that activate career change/rise (deterministic; "
        "the antardasha is the trigger; a listed pratyantardasha narrows it to months). This is "
        "ADDITIONAL to the career verdict, not a re-judging of it. Present the MOST LIKELY "
        "window first with its date range and WHY (the named karma significators).]"
    )
    return format_topic_timing_for_prompt(windows, now, header)
