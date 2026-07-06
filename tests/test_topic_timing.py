"""Tests for the generalized topic-timing core: tolerant date parsing, pratyantar
drill-down, condition-weighted scoring, best-window-first formatting, and the
double-transit month math + month-aware transit date resolution."""
from datetime import datetime, timezone

from models.chart import BirthData, DashaData, HouseData, NormalizedChart, PlanetPosition
from services.rule_engine.engine import run_rule_engine
from services.topic_timing import (
    build_topic_timing, format_topic_timing_for_prompt, generic_significators,
    parse_dasha_dt,
)
from services.transit_calendar import double_transit_months, month_range
from services.transit_engine import resolve_transit_date
from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _p(name, lon, sign, house):
    return PlanetPosition(planet=name, longitude=lon, sign=sign, house=house, nakshatra="",
                          nakshatra_pada=1, is_retrograde=False, degree_in_sign=lon % 30)


def _chart(dasha_periods):
    planets = {
        "Sun": _p("Sun", 125.5, "Leo", 5), "Moon": _p("Moon", 30.3, "Taurus", 2),
        "Mars": _p("Mars", 9.9, "Aries", 1), "Mercury": _p("Mercury", 140.7, "Leo", 5),
        "Jupiter": _p("Jupiter", 250.6, "Sagittarius", 9), "Venus": _p("Venus", 188.0, "Libra", 7),
        "Saturn": _p("Saturn", 300.8, "Aquarius", 11),
        "Rahu": _p("Rahu", 75.0, "Gemini", 3), "Ketu": _p("Ketu", 255.0, "Sagittarius", 9),
    }
    return NormalizedChart(
        user_id="t", birth_data=BirthData(date="2000-01-01", time="12:00", latitude=0.0,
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


def test_parse_dasha_dt_handles_z_suffix_and_naive():
    z = parse_dasha_dt("2027-01-01T00:00:00Z")
    assert z is not None and z.tzinfo is not None
    naive = parse_dasha_dt("2027-01-01T00:00:00")
    assert naive is not None and naive.tzinfo is not None
    # Both must compare cleanly against an aware `now` (this used to crash the request).
    assert z > NOW and naive > NOW
    assert parse_dasha_dt("") is None and parse_dasha_dt("garbage") is None


def test_z_suffix_windows_are_not_silently_dropped():
    dashas = [{"name": "Venus", "antardasha": [
        {"name": "Moon", "start": "2027-01-01T00:00:00Z", "end": "2028-06-01T00:00:00Z"},
    ]}]
    chart = _chart(dashas)
    rules = run_rule_engine(chart)
    sig = {"Moon": "the Darakaraka", "Venus": "the 7th lord"}
    windows = build_topic_timing(chart, rules, sig, NOW)
    assert len(windows) == 1 and windows[0].antar_lord == "Moon"


def test_pratyantar_hits_attached_for_significator_praty_lords():
    dashas = [{"name": "Venus", "antardasha": [
        {"name": "Moon", "start": "2027-01-01T00:00:00+00:00", "end": "2028-06-01T00:00:00+00:00",
         "pratyantardasha": [
             {"name": "Venus", "start": "2027-03-01T00:00:00+00:00", "end": "2027-05-15T00:00:00+00:00"},
             {"name": "Sun", "start": "2027-05-15T00:00:00+00:00", "end": "2027-07-01T00:00:00+00:00"},
         ]},
    ]}]
    chart = _chart(dashas)
    rules = run_rule_engine(chart)
    sig = {"Moon": "the Darakaraka", "Venus": "the 7th lord & karaka"}
    windows = build_topic_timing(chart, rules, sig, NOW)
    assert windows and windows[0].praty_hits
    hit = windows[0].praty_hits[0]
    assert hit.lord == "Venus" and hit.start.year == 2027
    block = format_topic_timing_for_prompt(windows, NOW, "[X TIMING]")
    assert "pratyantardasha" in block and "Month-level triggers" in block


def test_condition_multiplier_ranks_strong_lord_above_weak():
    # Two windows with identical significator load; the antar lord in better condition
    # (own-sign Venus vs debilitated-ish placement) must outrank the other.
    dashas = [{"name": "Venus", "antardasha": [
        {"name": "Venus", "start": "2027-01-01T00:00:00+00:00", "end": "2028-01-01T00:00:00+00:00"},
        {"name": "Moon", "start": "2028-01-01T00:00:00+00:00", "end": "2029-01-01T00:00:00+00:00"},
    ]}]
    chart = _chart(dashas)
    rules = run_rule_engine(chart)
    sig = {"Venus": "the 7th lord", "Moon": "the Darakaraka"}

    class _St:
        def __init__(self, rel):
            self.relative = rel
            self.band = "strong" if rel > 0.7 else "weak"
    strengths = {"Venus": _St(0.9), "Moon": _St(0.2)}
    windows = build_topic_timing(chart, rules, sig, NOW, strengths=strengths)
    by_ad = {w.antar_lord: w for w in windows}
    assert by_ad["Venus"].score > by_ad["Moon"].score


def test_format_leads_with_highest_scored_window_not_first_chronological():
    dashas = [{"name": "Mars", "antardasha": [
        {"name": "Saturn", "start": "2026-06-01T00:00:00+00:00", "end": "2027-06-01T00:00:00+00:00"},
    ]}, {"name": "Venus", "antardasha": [
        {"name": "Venus", "start": "2030-01-01T00:00:00+00:00", "end": "2031-01-01T00:00:00+00:00"},
    ]}]
    chart = _chart(dashas)
    rules = run_rule_engine(chart)
    # Saturn only qualifies via a weak reason; Venus is a double significator (MD+AD).
    sig = {"Saturn": "a planet aspecting the house", "Venus": "the 7th lord & karaka"}
    windows = build_topic_timing(chart, rules, sig, NOW)
    block = format_topic_timing_for_prompt(windows, NOW, "[X TIMING]")
    first_line = block.splitlines()[1]
    assert "MOST LIKELY" in first_line and "Venus" in first_line


def test_generic_significators_children():
    chart = _chart([])
    rules = run_rule_engine(chart)
    sig = generic_significators(chart, rules, "children")
    # Aries lagna: 5th lord Sun; Jupiter/Moon karakas.
    assert "Sun" in sig and "Jupiter" in sig and "Moon" in sig


def test_double_transit_month_math():
    # Target: Libra (index 6). Jupiter in Gemini (idx 2) aspects 2+4=6 (5th sign-aspect) —
    # touches. Saturn in Aries (idx 0) aspects 0+6=6 (7th aspect) — touches. Both -> hit.
    calendar = {
        "2027-03": {"Jupiter": "Gemini", "Saturn": "Aries"},
        "2027-04": {"Jupiter": "Cancer", "Saturn": "Aries"},   # Jupiter 3+? 3,7,9,11 -> no 6
    }
    hits = double_transit_months(calendar, {6})
    assert hits == ["2027-03"]


def test_month_range_caps_and_spans_year_boundary():
    months = month_range(datetime(2026, 11, 1), datetime(2027, 2, 1))
    assert months == ["2026-11", "2026-12", "2027-01", "2027-02"]
    assert len(month_range(datetime(2026, 1, 1), datetime(2040, 1, 1), cap=36)) == 36


def test_resolve_transit_date_month_aware():
    now = datetime(2026, 7, 6, tzinfo=timezone.utc)
    d = resolve_transit_date(["march 2027"], now)
    assert (d.year, d.month) == (2027, 3)
    # Bare month already past this year rolls to next year.
    d2 = resolve_transit_date(["march"], now)
    assert (d2.year, d2.month) == (2027, 3)
    d3 = resolve_transit_date(["december"], now)
    assert (d3.year, d3.month) == (2026, 12)
    d4 = resolve_transit_date(["2028"], now)
    assert (d4.year, d4.month) == (2028, 7)


def test_project_from_tree_prefers_stored_prokerala_periods():
    """Forward-dated questions must read Prokerala's stored tree, not local arithmetic."""
    from services.dasha_projection import project_from_tree
    dashas = [{
        "name": "Venus",
        "start": "2020-01-01T00:00:00+00:00", "end": "2040-01-01T00:00:00+00:00",
        "antardasha": [
            {"name": "Sun", "start": "2026-01-01T00:00:00+00:00", "end": "2027-01-01T00:00:00+00:00",
             "pratyantardasha": [
                 {"name": "Moon", "start": "2026-06-01T00:00:00+00:00", "end": "2026-08-15T00:00:00+00:00"},
             ]},
            {"name": "Moon", "start": "2027-01-01T00:00:00+00:00", "end": "2028-06-01T00:00:00+00:00"},
        ],
    }]
    chart = _chart(dashas)
    proj = project_from_tree(chart, datetime(2026, 7, 1, tzinfo=timezone.utc), current_antar="Sun")
    assert proj is not None
    assert proj.maha_lord == "Venus" and proj.antar_lord == "Sun"
    assert proj.pratyantar_lord == "Moon"          # praty level read from the tree too
    assert proj.is_future is False                  # same antar as current
    proj2 = project_from_tree(chart, datetime(2027, 6, 1, tzinfo=timezone.utc), current_antar="Sun")
    assert proj2.antar_lord == "Moon" and proj2.is_future is True
    # Target beyond the tree -> None (caller falls back to arithmetic).
    assert project_from_tree(chart, datetime(2050, 1, 1, tzinfo=timezone.utc)) is None
