"""Shukla-Pal (SP mode) scoring: dasha promise, transit promise, EOC, orchestration."""
import asyncio
from datetime import datetime, timezone

from models.chart import BirthData, DashaData, HouseData, NormalizedChart, PlanetPosition
from services import sp_timing, transit_calendar
from services.rule_engine.aspect_engine import get_aspects_by_planet
from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS

NOW = datetime(2026, 7, 1, tzinfo=timezone.utc)


def _p(name, lon, sign, house):
    return PlanetPosition(planet=name, longitude=lon, sign=sign, house=house, nakshatra="",
                          nakshatra_pada=1, is_retrograde=False, degree_in_sign=lon % 30)


def _chart(raw=None):
    # Aries lagna, Scorpio Moon (the shared test fixture chart).
    planets = {
        "Sun": _p("Sun", 102.8, "Cancer", 4), "Moon": _p("Moon", 221.18, "Scorpio", 8),
        "Mars": _p("Mars", 231.9, "Scorpio", 8), "Mercury": _p("Mercury", 94.73, "Cancer", 4),
        "Jupiter": _p("Jupiter", 69.75, "Gemini", 3), "Venus": _p("Venus", 62.97, "Gemini", 3),
        "Saturn": _p("Saturn", 48.13, "Taurus", 2),
        "Rahu": _p("Rahu", 70.70, "Gemini", 3), "Ketu": _p("Ketu", 250.70, "Sagittarius", 9),
    }
    return NormalizedChart(
        user_id="t", birth_data=BirthData(date="2001-07-29", time="23:45", latitude=18.52,
                                          longitude=73.85, timezone="Asia/Kolkata",
                                          place_name="Pune"),
        lagna_sign="Aries", lagna_degree=10.0, moon_sign="Scorpio", sun_sign="Cancer",
        nakshatra="", nakshatra_pada=1, planets=planets,
        houses={i: HouseData(house_number=i, sign=ZODIAC_SIGNS[(i - 1) % 12],
                             lord=SIGN_RULERS[ZODIAC_SIGNS[(i - 1) % 12]], degree=0)
                for i in range(1, 13)},
        dasha=DashaData(maha_dasha_lord="Venus", maha_dasha_start="", maha_dasha_end="",
                        antar_dasha_lord="Jupiter", antar_dasha_start="", antar_dasha_end=""),
        raw_prokerala_response=raw or {},
    )


class _Rules:
    """Minimal RuleEngineResult stand-in: house lords + real whole-sign aspects."""
    def __init__(self, chart):
        lagna_idx = ZODIAC_SIGNS.index(chart.lagna_sign)
        self.house_lords = {
            h: SIGN_RULERS[ZODIAC_SIGNS[(lagna_idx + h - 1) % 12]] for h in range(1, 13)
        }
        self.aspects_by_planet = get_aspects_by_planet(chart)


# --- toggle detection ---

def test_sp_trigger_detection():
    assert sp_timing.is_sp_request("sp mode: when will I get married?")
    assert sp_timing.is_sp_request("[SP] when will I marry")
    assert sp_timing.is_sp_request("use SP Mode for this")
    assert not sp_timing.is_sp_request("when will I get married?")
    assert not sp_timing.is_sp_request("is spirituality my path")


# --- the EOC formula ---

def test_eoc_formula():
    assert sp_timing.eoc(4, 11) == 100.0
    assert sp_timing.eoc(3, 11) == 82.9      # only x>=3 windows can clear the 65% bar
    assert sp_timing.eoc(2, 11) == 63.7
    assert sp_timing.eoc(0, 11) == 0.0
    assert sp_timing.eoc(4, 0) == 0.0
    assert sp_timing.eoc(4, 6) == 80.9


def test_bhavat_bhavam():
    assert sp_timing._bb(9) == 5             # the 9th from the 9th
    assert sp_timing._bb(7) == 1
    assert sp_timing._bb(2) == 3
    assert sp_timing._bb(11) == 9


# --- Step 1: dasha promise on D1 ---

def test_dasha_promise_marriage_venus_jupiter_full_score():
    chart = _chart()
    rules = _Rules(chart)
    # Venus lords 2 & 7 (event houses); Jupiter (h3) aspects 7 & 11; Mars (lagna lord,
    # h8) aspects 2 & 11; karaka Venus IS the MD lord -> all four requirements score.
    x, reasons = sp_timing.sp_dasha_promise(chart, rules, "marriage", "Venus", "Jupiter")
    assert x == 4
    assert len(reasons) == 4


def test_dasha_promise_unrelated_lords_loses_house_association():
    chart = _chart()
    rules = _Rules(chart)
    # Sun/Ketu for marriage: only the 5th of the four event houses is touched (under
    # 50%) so the primary house-association requirement fails; the window-independent
    # requirements (lagna lord, bhavat bhavam via Ketu's aspect on the 1st, karaka
    # aspect contact) still score — 3/4 caps this pair's EOC at 82.9, vs 100 for
    # Venus/Jupiter.
    x, reasons = sp_timing.sp_dasha_promise(chart, rules, "marriage", "Sun", "Ketu")
    assert x == 3
    assert not any("of the event houses" in r for r in reasons)


# --- Step 2: transit promise ---

def _positions():
    # Crafted month: Venus in Libra, Jupiter in Aries, Saturn in Capricorn, Mars in Aries.
    return {"Venus": "Libra", "Jupiter": "Aries", "Saturn": "Capricorn", "Mars": "Aries",
            "Sun": "Cancer", "Moon": "Cancer", "Mercury": "Leo",
            "Rahu": "Aquarius", "Ketu": "Leo"}


def test_transit_promise_marriage_double_transit_dominates():
    chart = _chart()
    rules = _Rules(chart)
    y, reasons = sp_timing.sp_transit_promise(
        chart, _positions(), "marriage", "Venus", "Saturn", rules.house_lords[1]
    )
    # MD Venus in Libra: touches only the 7th (1 of 4 < 50%) -> 0.
    # AD Saturn in Capricorn: from the Moon (3rd house transit) it hits the 5th
    # directly plus the 2nd and 11th via their bhavat bhavams -> 1 (Chandra side only).
    # Lagna lord Mars in Aries: hits the 7th by drishti -> 1.
    # Karaka Venus: same as MD -> 0.
    # Double transit: Jupiter (Aries) + Saturn (Capricorn) both cast on event-house
    # signs/lords from BOTH lagnas -> 4.
    assert y == 6
    assert any("double transit" in r and "(4)" in r for r in reasons)
    assert sp_timing.eoc(4, y) == 80.9


def test_transit_promise_empty_positions():
    chart = _chart()
    rules = _Rules(chart)
    y, reasons = sp_timing.sp_transit_promise(
        chart, {}, "marriage", "Venus", "Jupiter", rules.house_lords[1]
    )
    assert y == 0 and reasons == []


# --- orchestration + formatting ---

def _raw_tree():
    return {"data": {"dasha_periods": [
        {"name": "Venus", "antardasha": [
            {"name": "Jupiter", "start": "2026-09-01T00:00:00Z",
             "end": "2027-02-01T00:00:00Z", "pratyantardasha": []},
            {"name": "Sun", "start": "2027-02-01T00:00:00Z",
             "end": "2027-08-01T00:00:00Z", "pratyantardasha": []},
        ]},
    ]}}


def test_build_sp_timing_end_to_end(monkeypatch):
    chart = _chart(raw=_raw_tree())
    rules = _Rules(chart)

    async def _fake_calendar(months):
        return {m: _positions() for m in months}

    monkeypatch.setattr(transit_calendar, "sign_calendar", _fake_calendar)
    result = asyncio.run(sp_timing.build_sp_timing(chart, rules, "marriage", NOW))
    assert result is not None and result.topic == "marriage"
    assert result.windows, "expected at least one scored window"
    best = result.windows[0]
    assert best.md_lord == "Venus" and best.ad_lord == "Jupiter"
    assert best.dasha_points == 4
    assert best.months, "months inside the window should be transit-scored"
    # Every scored month uses the crafted positions -> y=6 -> EOC 80.9 with x=4.
    assert best.months[0].eoc_pct == 80.9

    block = sp_timing.format_sp_for_prompt(result)
    assert "SP TIMING" in block and "Shukla-Pal" in block
    assert "dasha promise 4/4" in block
    assert "EOC 80.9%" in block


def test_build_sp_timing_unknown_topic():
    chart = _chart(raw=_raw_tree())
    rules = _Rules(chart)
    assert asyncio.run(sp_timing.build_sp_timing(chart, rules, "nonsense", NOW)) is None


def test_format_empty():
    assert sp_timing.format_sp_for_prompt(None) == ""
