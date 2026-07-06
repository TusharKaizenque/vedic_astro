"""
Panchanga at birth — tithi, vara, yoga, karana (nakshatra already handled elsewhere).

All four are PURE FUNCTIONS of the stored Prokerala Sun/Moon longitudes and the birth
date — no API call, no ephemeris. Classically these color temperament and are inputs to
compatibility; they give the broad reading another independent, chart-specific layer.

  tithi  = (Moon - Sun) / 12°           (lunar day, 30 per month, 5 natures)
  yoga   = (Sun + Moon) / 13°20'        (27 luni-solar yogas)
  karana = half-tithi                   (60 per month, 11 names)
  vara   = weekday of birth             (planetary day lord)
"""
from __future__ import annotations

from datetime import date, datetime

_TITHI_NAMES = [
    "Pratipada", "Dwitiya", "Tritiya", "Chaturthi", "Panchami", "Shashthi", "Saptami",
    "Ashtami", "Navami", "Dashami", "Ekadashi", "Dwadashi", "Trayodashi", "Chaturdashi",
]
# 5 tithi natures, cycling every 5 lunar days (classical Nanda..Purna groups).
_TITHI_NATURE = ["Nanda (joyful)", "Bhadra (auspicious)", "Jaya (victorious)",
                 "Rikta (austere)", "Purna (complete)"]

_YOGA_NAMES = [
    "Vishkambha", "Priti", "Ayushman", "Saubhagya", "Shobhana", "Atiganda", "Sukarma",
    "Dhriti", "Shoola", "Ganda", "Vriddhi", "Dhruva", "Vyaghata", "Harshana", "Vajra",
    "Siddhi", "Vyatipata", "Variyan", "Parigha", "Shiva", "Siddha", "Sadhya", "Shubha",
    "Shukla", "Brahma", "Indra", "Vaidhriti",
]

_MOVABLE_KARANAS = ["Bava", "Balava", "Kaulava", "Taitila", "Garaja", "Vanija", "Vishti"]
_FIXED_KARANAS = {57: "Shakuni", 58: "Chatushpada", 59: "Naga"}  # last three half-tithis

_VARA_LORDS = ["Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Sun"]
# Python weekday(): Monday=0 ... Sunday=6 — aligned with the lords list above.


def tithi_of(sun_lon: float, moon_lon: float) -> tuple[str, str]:
    """(tithi name incl. paksha, nature group)."""
    idx = int(((moon_lon - sun_lon) % 360.0) // 12.0)          # 0..29
    paksha = "Shukla" if idx < 15 else "Krishna"
    within = idx % 15
    name = "Purnima" if idx == 14 else "Amavasya" if idx == 29 else _TITHI_NAMES[within]
    nature = _TITHI_NATURE[within % 5]
    return f"{paksha} {name}", nature


def yoga_of(sun_lon: float, moon_lon: float) -> str:
    idx = int(((sun_lon + moon_lon) % 360.0) // (360.0 / 27.0))  # 0..26
    return _YOGA_NAMES[idx]


def karana_of(sun_lon: float, moon_lon: float) -> str:
    half = int(((moon_lon - sun_lon) % 360.0) // 6.0)            # 0..59
    if half == 0:
        return "Kimstughna"
    if half in _FIXED_KARANAS:
        return _FIXED_KARANAS[half]
    return _MOVABLE_KARANAS[(half - 1) % 7]


def vara_of(birth_date: str) -> tuple[str, str]:
    """(weekday name, planetary day lord) from the local birth date."""
    try:
        d = datetime.fromisoformat(str(birth_date)[:10]).date()
    except (ValueError, TypeError):
        return "", ""
    return d.strftime("%A"), _VARA_LORDS[d.weekday()]


def format_panchanga_for_prompt(chart) -> str:
    """Compact birth-panchanga block. '' when Sun/Moon longitudes are unavailable."""
    sun = chart.planets.get("Sun")
    moon = chart.planets.get("Moon")
    if sun is None or moon is None:
        return ""
    tithi, nature = tithi_of(sun.longitude, moon.longitude)
    yoga = yoga_of(sun.longitude, moon.longitude)
    karana = karana_of(sun.longitude, moon.longitude)
    day, lord = vara_of(chart.birth_data.date)
    lines = [
        "[BIRTH PANCHANGA — the five limbs of the birth moment (derived from the stored "
        "longitudes). A temperament layer: mention at most one of these where it "
        "reinforces a signature; do not list them all.]",
        f"Tithi: {tithi} — a {nature} lunar day",
        f"Nitya yoga: {yoga}",
        f"Karana: {karana}",
    ]
    if day:
        lines.append(f"Vara: born on a {day}, ruled by {lord}")
    return "\n".join(lines)
