"""
Placement Focus — dedicated evidence block for "what does my Saturn / my 10th house mean"
questions.

The intent classifier extracts planet/house entities, but they were never consumed: a
question about a specific placement collapsed into a generic topic reading that often
never mentioned the asked-about planet. This block puts the ASKED-ABOUT placements front
and center: position, dignity, nakshatra, lordships, conjunctions, aspects received/cast,
dispositor — everything deterministic the narrator needs to answer THAT question.
"""
from __future__ import annotations

from models.chart import NormalizedChart
from services.rule_engine.conjunction_engine import planets_conjunct
from services.rule_engine.dispositor_engine import dispositor_of
from services.rule_engine.engine import RuleEngineResult
from utils.nakshatras import traits_of


def _ord(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def build_placement_block(
    chart: NormalizedChart,
    rules: RuleEngineResult,
    planets: list[str],
    houses: list[int],
) -> str:
    """Deterministic dossier for each asked-about planet and house. '' when nothing asked."""
    lines: list[str] = []

    for name in planets[:3]:
        pos = chart.planets.get(name)
        if not pos:
            continue
        dignity = rules.planet_strengths.get(name, "")
        fn = rules.functional_nature.get(name, "unknown")
        lorded = sorted(h for h, lord in rules.house_lords.items() if lord == name)
        conj = planets_conjunct(chart, name)
        aspects_cast = rules.aspects_by_planet.get(name, [])
        parts = [
            f"{name}: {pos.sign} ({dignity})" if dignity else f"{name}: {pos.sign}",
            f"house {pos.house}",
        ]
        if pos.nakshatra:
            parts.append(f"nakshatra {pos.nakshatra}")
        if fn != "unknown":
            parts.append(f"functional {fn} for this lagna")
        if lorded:
            parts.append("lords the " + " & ".join(_ord(h) for h in lorded) + " house(s)")
        if conj:
            parts.append("conjunct " + ", ".join(conj))
        if aspects_cast:
            parts.append("aspects house(s) " + ", ".join(str(h) for h in aspects_cast))
        disp = dispositor_of(chart, name)
        if disp:
            disp_pos = chart.planets.get(disp)
            if disp_pos:
                parts.append(f"dispositor {disp} (in {disp_pos.sign}, house {disp_pos.house})")
        if pos.is_retrograde:
            parts.append("retrograde")
        lines.append("  - " + " | ".join(parts))
        if pos.nakshatra:
            traits = traits_of(pos.nakshatra)
            if traits:
                lines.append(f"    Nakshatra temperament: {traits}")

    for h in houses[:2]:
        house = chart.houses.get(h)
        if not house:
            continue
        lord = rules.house_lords.get(h, "")
        occupants = [n for n, p in chart.planets.items() if p.house == h]
        aspectors = rules.planets_aspecting_house.get(h, [])
        parts = [f"{_ord(h)} house: {house.sign}"]
        if lord:
            lp = chart.planets.get(lord)
            if lp:
                parts.append(f"lord {lord} placed in house {lp.house} ({lp.sign}, "
                             f"{rules.planet_strengths.get(lord, '')})")
        parts.append("occupants: " + (", ".join(occupants) if occupants else "none"))
        if aspectors:
            parts.append("aspected by " + ", ".join(aspectors))
        lines.append("  - " + " | ".join(parts))

    if not lines:
        return ""
    return (
        "[PLACEMENT FOCUS — the user asked about THESE specific placements. Answer the "
        "placement question directly and specifically FIRST (what this particular position "
        "gives THIS person), before any broader topic reading. Use only the facts below "
        "and the natal chart block.]\n" + "\n".join(lines)
    )
