"""
Varga Deep-Dive — read the topic's divisional chart AS A CHART, not just as dignities.

The verdict already cross-checks each significator's D9/D10/... SIGN dignity. But the
classical technique goes further: the divisional chart has its own lagna (derivable from
the D1 lagna longitude — pure arithmetic, no API call), and the domain is judged from
THAT chart's own topic house: the D10's 10th for career, the D9's 7th for marriage, the
D7's 5th for children. Because the varga lagna flips every few degrees of birth time,
this is the single most person-specific evidence layer in the pipeline — two people with
identical D1 lagnas and similar placements diverge here.

Deliberately PROMPT-ONLY evidence for now: it enriches the narration without touching
the calibrated verdict (verdict integration is gated on the famous-chart benchmark so
the weight change can be measured, not vibed — see IMPROVEMENT_PROMPTS.md #12).
"""
from __future__ import annotations

from models.chart import NormalizedChart
from services.rule_engine.varga_engine import sign_dignity, varga_sign
from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS

# Which house of the divisional chart carries the topic (from the varga's own lagna).
_VARGA_TOPIC_HOUSE: dict[str, int] = {
    "D2": 2, "D4": 4, "D7": 5, "D9": 7, "D10": 10, "D20": 9, "D24": 4,
}

_VARGA_NAMES = {
    "D2": "Hora (wealth)", "D4": "Chaturthamsa (property)", "D7": "Saptamsa (children)",
    "D9": "Navamsa (marriage/dharma)", "D10": "Dasamsa (career)",
    "D20": "Vimsamsa (spiritual practice)", "D24": "Chaturvimsamsa (education)",
}


def _abs_lagna_longitude(chart: NormalizedChart) -> float | None:
    if chart.lagna_sign not in ZODIAC_SIGNS:
        return None
    return ZODIAC_SIGNS.index(chart.lagna_sign) * 30.0 + float(chart.lagna_degree or 0.0)


def format_varga_deep_for_prompt(chart: NormalizedChart, varga: str, topic: str) -> str:
    """Compact divisional deep-dive block for a FOCUSED topic question. '' when the
    varga is unknown/D1 or the lagna can't be resolved."""
    if varga not in _VARGA_TOPIC_HOUSE:
        return ""
    lagna_lon = _abs_lagna_longitude(chart)
    if lagna_lon is None:
        return ""
    v_lagna = varga_sign(lagna_lon, varga)
    if not v_lagna:
        return ""
    v_lagna_idx = ZODIAC_SIGNS.index(v_lagna)
    house_num = _VARGA_TOPIC_HOUSE[varga]
    house_sign = ZODIAC_SIGNS[(v_lagna_idx + house_num - 1) % 12]
    house_lord = SIGN_RULERS.get(house_sign, "")

    positions = {
        name: varga_sign(pos.longitude, varga)
        for name, pos in chart.planets.items()
    }
    occupants = [
        f"{n} ({sign_dignity(n, s)})" for n, s in positions.items() if s == house_sign
    ]
    lagna_lord = SIGN_RULERS.get(v_lagna, "")
    lines = [
        f"[DIVISIONAL DEEP-DIVE — {varga} {_VARGA_NAMES[varga]} read as its own chart "
        f"(derived from the birth longitudes). This is the fine-grained, person-specific "
        f"layer for {topic}; weave 1-2 of its points into the technical section.]",
        f"{varga} lagna: {v_lagna}"
        + (f"; its lord {lagna_lord} sits in {positions.get(lagna_lord, 'n/a')} "
           f"({sign_dignity(lagna_lord, positions.get(lagna_lord, ''))}) in {varga}"
           if lagna_lord and positions.get(lagna_lord) else ""),
        f"The {varga} {house_num}th house ({topic} house of this chart) is {house_sign}; "
        + (f"occupied by {', '.join(occupants)}" if occupants else "unoccupied"),
    ]
    if house_lord:
        lord_sign = positions.get(house_lord, "")
        if lord_sign:
            lines.append(
                f"Its lord {house_lord} is in {lord_sign} "
                f"({sign_dignity(house_lord, lord_sign)}) in {varga}"
            )
    return "\n".join(lines)
