"""
Grounded Remedies — deterministic, affliction-linked, never fear-based.

Market research on AI astrologers is unambiguous: users ask for remedies constantly, and
the products that feel trustworthy give SPECIFIC, LOW-COST remedies tied to the exact
afflicting factor — never fear-based upsells ("buy this gemstone or face ruin"). This
module derives remedies purely from the chart's detected doshas and the weak/afflicting
significators of the active topics, from standard classical tables (mantra, vara/day
observance, dana/charity). Gemstones are mentioned only as optional and only for a WEAK
FUNCTIONAL BENEFIC (strengthening an afflicting malefic with a stone is a classical
error many shops make).

The LLM narrates ONLY from this block — it cannot invent remedies.
"""
from __future__ import annotations

from services.rule_engine.engine import RuleEngineResult

# Classical per-planet remedial associations (mantra, day, charity). Deliberately low-cost.
_PLANET_REMEDIES: dict[str, dict[str, str]] = {
    "Sun":     {"mantra": "Aditya Hridaya or 'Om Suryaya Namah'", "day": "Sunday",
                "charity": "offer water to the rising Sun; donate wheat or jaggery"},
    "Moon":    {"mantra": "'Om Chandraya Namah'", "day": "Monday",
                "charity": "donate rice or white cloth; spend time near water; care for your mother"},
    "Mars":    {"mantra": "Hanuman Chalisa or 'Om Mangalaya Namah'", "day": "Tuesday",
                "charity": "donate red lentils (masoor); physical discipline/exercise as an offering"},
    "Mercury": {"mantra": "'Om Budhaya Namah' or Vishnu Sahasranama", "day": "Wednesday",
                "charity": "donate green moong; feed cows; practice truthful, precise speech"},
    "Jupiter": {"mantra": "'Om Brihaspataye Namah' or Guru Beej mantra", "day": "Thursday",
                "charity": "donate turmeric, chana dal or books; respect teachers and elders"},
    "Venus":   {"mantra": "'Om Shukraya Namah' or Sri Suktam", "day": "Friday",
                "charity": "donate white sweets or curd; treat partners with fairness"},
    "Saturn":  {"mantra": "Hanuman Chalisa or 'Om Shanaishcharaya Namah'", "day": "Saturday",
                "charity": "donate black sesame, mustard oil or blankets; serve workers and the elderly"},
    "Rahu":    {"mantra": "'Om Rahave Namah' or Durga stuti", "day": "Saturday",
                "charity": "donate blankets to the homeless; avoid shortcuts and intoxicants"},
    "Ketu":    {"mantra": "'Om Ketave Namah' or Ganesha mantra", "day": "Tuesday",
                "charity": "feed dogs; donate multi-coloured blankets; regular meditation"},
}

_DOSHA_REMEDIES: dict[str, str] = {
    "Mangal Dosha": ("Worship Hanuman on Tuesdays; Kumbh Vivah rituals are traditional "
                     "before marriage; matching with another Manglik chart cancels it"),
    "Kaal Sarp Dosha": ("Rahu-Ketu shanti at a Shiva temple (classically at Trimbakeshwar "
                        "or Kalahasti); recite Maha Mrityunjaya mantra"),
    "Pitra Dosha": ("Perform Shraddha/Tarpan for ancestors, especially during Pitru Paksha; "
                    "feed crows and the needy on Amavasya"),
    "Grahan Dosha": ("Chant the Maha Mrityunjaya mantra; donate on eclipse days; "
                     "Surya/Chandra worship depending on the eclipsed luminary"),
    "Shrapit Dosha": ("Saturn-Rahu propitiation: Shani shanti on Saturdays plus Rahu dana "
                      "(blankets, black sesame)"),
}


def build_remedies_block(
    rules: RuleEngineResult,
    topic_assessments: list,
) -> str:
    """Deterministic remedies for the detected doshas + the dominant afflicting factors of
    the active topics. Returns '' when there is genuinely nothing to remedy (say so)."""
    lines: list[str] = []

    for dosha in rules.doshas_present or []:
        base = next((v for k, v in _DOSHA_REMEDIES.items() if k in dosha), "")
        if base:
            lines.append(f"  - {dosha}: {base}.")

    seen: set[str] = set()
    for a in topic_assessments or []:
        if a is None:
            continue
        for w in (getattr(a, "dominant_afflicting", None) or [])[:2]:
            if w.planet in seen or w.planet not in _PLANET_REMEDIES:
                continue
            seen.add(w.planet)
            r = _PLANET_REMEDIES[w.planet]
            lines.append(
                f"  - For {w.planet} ({w.role}, {w.band} — the pressure point in the "
                f"{a.topic} analysis): {r['mantra']} on {r['day']}s; {r['charity']}."
            )

    if not lines:
        return ""
    return (
        "[REMEDIES — deterministic, tied to THIS chart's actual afflictions. Present them "
        "as supportive practices, NEVER as fear or obligation ('many find it steadying "
        "to...'). Recommend ONLY what is below — no gemstones unless listed, no purchases, "
        "no rituals beyond these. Keep this a short closing part of the answer unless the "
        "user asked only for remedies.]\n" + "\n".join(lines)
    )


_REMEDY_KEYWORDS = ("remedy", "remedies", "upay", "upaay", "gemstone", "stone should i",
                    "mantra", "what should i do about", "how to reduce", "how to fix",
                    "solution for", "pariharam", "shanti", "donate")


def wants_remedies(message: str) -> bool:
    m = (message or "").lower()
    return any(k in m for k in _REMEDY_KEYWORDS)
