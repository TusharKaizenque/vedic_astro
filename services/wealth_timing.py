"""
Wealth Timing Engine — WHEN wealth flows, from the dasha of wealth significators.

Orthogonal to the wealth VERDICT (which already judges "how wealthy"): this answers a
different question — the periods when finances expand — so it confirms and extends rather
than re-litigating strength. Classical method: wealth fructifies in the maha/antar of a
Dhana significator — the 2nd lord (savings), 11th lord (gains), 9th lord (fortune), 5th lord
(speculation/purva-punya), Jupiter & Venus (karakas), the dispositors of the 2nd/11th lords,
and planets in/aspecting the 2nd & 11th. The antardasha is the trigger.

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


def _ord(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def wealth_significators(chart: NormalizedChart, rules: RuleEngineResult) -> dict[str, str]:
    sig: dict[str, str] = {}
    lagna_idx = ZODIAC_SIGNS.index(chart.lagna_sign) if chart.lagna_sign in ZODIAC_SIGNS else 0

    def lord(h: int) -> str:
        return SIGN_RULERS.get(ZODIAC_SIGNS[(lagna_idx + h - 1) % 12], "")

    l2, l11, l9, l5 = lord(2), lord(11), lord(9), lord(5)
    if l2:
        sig[l2] = "the 2nd lord (accumulated wealth & savings)"
    if l11:
        sig.setdefault(l11, "the 11th lord (gains & income)")
    if l9:
        sig.setdefault(l9, "the 9th lord (fortune & luck)")
    if l5:
        sig.setdefault(l5, "the 5th lord (speculation & past-life merit)")
    sig.setdefault("Jupiter", "Jupiter, the karaka of wealth & expansion")
    sig.setdefault("Venus", "Venus (affluence & luxury)")
    # Dispositors of the 2nd & 11th lords.
    for ll, label in ((l2, "2nd"), (l11, "11th")):
        p = chart.planets.get(ll)
        if p:
            disp = SIGN_RULERS.get(p.sign, "")
            if disp:
                sig.setdefault(disp, f"the dispositor of the {label} lord")
    # Planets in / aspecting the 2nd & 11th.
    for n, p in chart.planets.items():
        if p.house in (2, 11):
            sig.setdefault(n, f"a planet in the {_ord(p.house)} house of wealth")
    for h in (2, 11):
        for p in rules.planets_aspecting_house.get(h, []):
            sig.setdefault(p, f"a planet aspecting the {_ord(h)} house of wealth")
    return sig


def _flavor(maha_lord: str, antar_lord: str) -> str:
    lords = {maha_lord, antar_lord}
    notes = []
    if "Jupiter" in lords or "Venus" in lords:
        notes.append("expansion and steady financial growth")
    if "Rahu" in lords:
        notes.append("sudden gains, speculation or unconventional income")
    if "Saturn" in lords:
        notes.append("wealth built slowly through sustained effort and long-term assets")
    if "Mercury" in lords:
        notes.append("gains through business, trade or communication")
    return "; ".join(notes)


def build_wealth_timing(
    chart: NormalizedChart, rules: RuleEngineResult, now: datetime,
    horizon_years: int = 22, strengths: dict | None = None,
) -> list[TimingWindow]:
    sig = wealth_significators(chart, rules)
    return build_topic_timing(chart, rules, sig, now, horizon_years, strengths, flavor_fn=_flavor)


def format_wealth_timing_for_prompt(windows: list[TimingWindow], now: datetime) -> str:
    header = (
        "[WEALTH TIMING — the dasha periods when finances expand (deterministic; the antardasha "
        "is the trigger; a listed pratyantardasha narrows it to months). This is ADDITIONAL to "
        "the wealth verdict, not a re-judging of it. Present the MOST LIKELY window first with "
        "its date range and WHY (the named Dhana significators), as windows of months/years.]"
    )
    return format_topic_timing_for_prompt(windows, now, header)
