"""
Marriage Timing Engine — WHEN marriage is likely, from the dasha of marriage significators.

Classical method (BPHS Ch.18; B.V. Raman; K.N. Rao): marriage fructifies in the
mahadasha/antardasha of a MARRIAGE SIGNIFICATOR — the 7th lord, Venus (karaka), Jupiter,
the 2nd lord, the Darakaraka, the Upapada lord, the dispositor of the 7th lord, or any
planet in/aspecting the 7th. The antardasha (sub-period) is the actual trigger; the
mahadasha sets the stage. "Dasha decides WHETHER, transit decides the exact WHEN."

This engine reads Prokerala's own nested dasha tree (already stored on the chart — no new
API call, no local dasha math), flattens it to maha/antar windows, and scores each future
window by how many marriage significators rule it. The Jupiter–Saturn double transit is the
classical confirmation of the exact month; we flag it as the confirmation step rather than
computing future transits (which would cost API credits).
"""
from __future__ import annotations

from datetime import datetime

from models.chart import NormalizedChart
from services.rule_engine.engine import RuleEngineResult
from services.topic_timing import (
    TimingWindow, build_topic_timing, format_topic_timing_for_prompt,
)
from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS
from utils.jaimini import darakaraka


def _idx(sign: str) -> int:
    return ZODIAC_SIGNS.index(sign) if sign in ZODIAC_SIGNS else 0


def _arudha_idx(house_idx: int, lord_idx: int) -> int:
    arudha = (2 * lord_idx - house_idx) % 12
    if arudha == house_idx or arudha == (house_idx + 6) % 12:
        arudha = (arudha + 9) % 12
    return arudha


def marriage_significators(chart: NormalizedChart, rules: RuleEngineResult) -> dict[str, str]:
    """planet → the reason it activates marriage (first/strongest reason wins)."""
    sig: dict[str, str] = {}
    lagna_idx = _idx(chart.lagna_sign)
    seventh = ZODIAC_SIGNS[(lagna_idx + 6) % 12]
    second = ZODIAC_SIGNS[(lagna_idx + 1) % 12]
    l7 = SIGN_RULERS.get(seventh, "")
    l2 = SIGN_RULERS.get(second, "")

    if l7:
        sig[l7] = "the 7th lord (lord of the marriage house)"
    if l2:
        sig.setdefault(l2, "the 2nd lord (family expansion)")
    sig.setdefault("Venus", "Venus, the natural karaka of marriage")
    sig.setdefault("Jupiter", "Jupiter (karaka of husband / general blessing on marriage)")
    dk = darakaraka(chart)
    if dk:
        sig.setdefault(dk, "the Darakaraka (Jaimini significator of the spouse)")
    # Dispositor of the 7th lord
    l7pos = chart.planets.get(l7)
    if l7pos:
        disp = SIGN_RULERS.get(l7pos.sign, "")
        if disp:
            sig.setdefault(disp, "the dispositor of the 7th lord")
    # Upapada Lagna lord
    tl = SIGN_RULERS.get(ZODIAC_SIGNS[(lagna_idx + 11) % 12], "")
    tlpos = chart.planets.get(tl)
    if tlpos:
        ul_idx = _arudha_idx((lagna_idx + 11) % 12, _idx(tlpos.sign))
        ul_lord = SIGN_RULERS.get(ZODIAC_SIGNS[ul_idx], "")
        if ul_lord:
            sig.setdefault(ul_lord, "the Upapada Lagna lord (marriage as an institution)")
    # Planets in / aspecting the 7th
    for n, p in chart.planets.items():
        if p.house == 7:
            sig.setdefault(n, "a planet occupying the 7th house")
    for p in rules.planets_aspecting_house.get(7, []):
        sig.setdefault(p, "a planet aspecting the 7th house")
    return sig


def _flavor(maha_lord: str, antar_lord: str, l7: str) -> str:
    lords = {maha_lord, antar_lord}
    notes = []
    if "Venus" in lords or l7 in lords:
        notes.append("a timely, favourable opening for marriage")
    if "Jupiter" in lords:
        notes.append("Jupiter blesses the period, classically auspicious for marriage")
    if "Saturn" in lords:
        notes.append("Saturn can delay the timing but tends to make the union mature and lasting")
    if "Rahu" in lords:
        notes.append("Rahu can bring a sudden, unconventional, or cross-cultural match")
    if "Ketu" in lords:
        notes.append("Ketu can make the timing karmic or detached")
    return "; ".join(notes)


def build_marriage_timing(
    chart: NormalizedChart, rules: RuleEngineResult, now: datetime,
    horizon_years: int = 22, strengths: dict | None = None,
) -> list[TimingWindow]:
    """Future maha/antar windows ruled by a marriage significator, condition-weighted, with
    pratyantar month-level triggers (shared topic_timing core)."""
    sig = marriage_significators(chart, rules)
    lagna_idx = _idx(chart.lagna_sign)
    l7 = SIGN_RULERS.get(ZODIAC_SIGNS[(lagna_idx + 6) % 12], "")
    return build_topic_timing(
        chart, rules, sig, now, horizon_years, strengths,
        flavor_fn=lambda md, ad: _flavor(md, ad, l7),
    )


def format_marriage_timing_for_prompt(windows: list[TimingWindow], now: datetime) -> str:
    header = (
        "[MARRIAGE TIMING — derived from the dasha of marriage significators (deterministic; "
        "the antardasha is the trigger; a listed pratyantardasha narrows it to months). "
        "Present the MOST LIKELY window first with its date range and WHY (the named "
        "significators), then the alternatives. Frame windows as ranges of months, never an "
        "exact day.]"
    )
    return format_topic_timing_for_prompt(windows, now, header)
