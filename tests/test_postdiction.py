"""Postdiction onboarding: past-window selection, phrasing, and outcome detection."""
from datetime import datetime, timezone

from models.chart import BirthData, DashaData, HouseData, NormalizedChart, PlanetPosition
from services.postdiction import (
    build_postdictions, detect_outcome, format_postdictions_for_prompt,
)
from services.rule_engine.engine import run_rule_engine
from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS

NOW = datetime(2026, 7, 1, tzinfo=timezone.utc)


def _p(name, lon, sign, house):
    return PlanetPosition(planet=name, longitude=lon, sign=sign, house=house, nakshatra="",
                          nakshatra_pada=1, is_retrograde=False, degree_in_sign=lon % 30)


def _chart(dasha_periods, birth_date="1995-01-01"):
    planets = {
        "Sun": _p("Sun", 125.5, "Leo", 5), "Moon": _p("Moon", 30.3, "Taurus", 2),
        "Mars": _p("Mars", 9.9, "Aries", 1), "Mercury": _p("Mercury", 140.7, "Leo", 5),
        "Jupiter": _p("Jupiter", 250.6, "Sagittarius", 9), "Venus": _p("Venus", 188.0, "Libra", 7),
        "Saturn": _p("Saturn", 280.8, "Capricorn", 10),
        "Rahu": _p("Rahu", 75.0, "Gemini", 3), "Ketu": _p("Ketu", 255.0, "Sagittarius", 9),
    }
    return NormalizedChart(
        user_id="t", birth_data=BirthData(date=birth_date, time="12:00", latitude=0.0,
                                          longitude=0.0, timezone="UTC", place_name="x"),
        lagna_sign="Aries", lagna_degree=5.0, moon_sign="Taurus", sun_sign="Leo",
        nakshatra="", nakshatra_pada=1, planets=planets,
        houses={i: HouseData(house_number=i, sign=ZODIAC_SIGNS[(i - 1) % 12],
                             lord=SIGN_RULERS[ZODIAC_SIGNS[(i - 1) % 12]], degree=0)
                for i in range(1, 13)},
        dasha=DashaData(maha_dasha_lord="Venus", maha_dasha_start="", maha_dasha_end="",
                        antar_dasha_lord="Sun", antar_dasha_start="", antar_dasha_end=""),
        raw_prokerala_response={"dasha_periods": dasha_periods},
    )


# Aries lagna: Saturn = 10th & 11th lord (career core), Sun = career karaka; a past
# Saturn MD / Sun AD window is a double-significator career window.
_PAST_CAREER = [{
    "name": "Saturn",
    "antardasha": [
        {"name": "Sun", "start": "2018-03-01T00:00:00+00:00", "end": "2019-02-01T00:00:00+00:00"},
        # In-adulthood but single-significator (Moon is not a career core lord/karaka).
        {"name": "Moon", "start": "2019-02-01T00:00:00+00:00", "end": "2020-09-01T00:00:00+00:00"},
    ],
}]


def test_past_double_significator_window_selected():
    chart = _chart(_PAST_CAREER)
    pds = build_postdictions(chart, run_rule_engine(chart), NOW)
    assert pds, "expected at least one postdiction"
    career = [p for p in pds if p.topic == "career"]
    assert career and career[0].start.year == 2018
    assert "Saturn–Sun period" in career[0].statement
    assert "career" in career[0].statement


def test_childhood_windows_excluded():
    # Same windows but the person was born in 2004 → 2018 window is age 14 → excluded.
    chart = _chart(_PAST_CAREER, birth_date="2004-06-01")
    pds = build_postdictions(chart, run_rule_engine(chart), NOW)
    assert all(p.topic != "career" for p in pds)


def test_future_windows_never_selected():
    future = [{"name": "Saturn", "antardasha": [
        {"name": "Sun", "start": "2030-01-01T00:00:00+00:00", "end": "2031-01-01T00:00:00+00:00"},
    ]}]
    chart = _chart(future)
    assert build_postdictions(chart, run_rule_engine(chart), NOW) == []


def test_format_block_instructs_one_question():
    chart = _chart(_PAST_CAREER)
    pds = build_postdictions(chart, run_rule_engine(chart), NOW)
    block = format_postdictions_for_prompt(pds)
    assert "POSTDICTION ONBOARDING" in block and "ONE" in block


def test_detect_outcome():
    assert detect_outcome("yes, that happened! I changed jobs then") == "confirmed"
    assert detect_outcome("no, nothing like that") == "denied"
    assert detect_outcome("When will I get married?") is None
    # Long new questions are not treated as answers even if they contain 'yes'.
    long_q = "yes but what I really want to know is " + "word " * 30
    assert detect_outcome(long_q) is None
