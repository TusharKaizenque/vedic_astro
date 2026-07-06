"""D20/D60 division formulas, varga-lagna deep-dive, birth panchanga, Indu Lagna."""
from models.chart import BirthData, DashaData, HouseData, NormalizedChart, PlanetPosition
from services.rule_engine.varga_engine import varga_sign
from services.special_points import format_indu_lagna_for_prompt, indu_lagna
from services.varga_deep import format_varga_deep_for_prompt
from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS
from utils.panchanga import karana_of, tithi_of, vara_of, yoga_of


def _p(name, lon, sign, house):
    return PlanetPosition(planet=name, longitude=lon, sign=sign, house=house, nakshatra="",
                          nakshatra_pada=1, is_retrograde=False, degree_in_sign=lon % 30)


def _chart():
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
        dasha=DashaData(maha_dasha_lord="Ketu", maha_dasha_start="", maha_dasha_end="",
                        antar_dasha_lord="Ketu", antar_dasha_start="", antar_dasha_end=""),
    )


# --- D20 Vimsamsa (movable->Aries, fixed->Sagittarius, dual->Leo; 1.5-degree parts) ---

def test_d20_movable_sign_counts_from_aries():
    # 0.0 deg Aries (movable): part 0 -> Aries.
    assert varga_sign(0.0, "D20") == "Aries"
    # 3.1 deg Aries: part 2 -> Gemini.
    assert varga_sign(3.1, "D20") == "Gemini"


def test_d20_fixed_sign_counts_from_sagittarius():
    # 5.0 deg Taurus (fixed, lon 35.0): part 3 -> Sagittarius + 3 = Pisces.
    assert varga_sign(35.0, "D20") == "Pisces"


def test_d20_dual_sign_counts_from_leo():
    # 0.5 deg Gemini (dual, lon 60.5): part 0 -> Leo.
    assert varga_sign(60.5, "D20") == "Leo"


# --- D60 Shashtiamsa (0.5-degree parts counted from the sign itself) ---

def test_d60_counts_from_own_sign():
    assert varga_sign(0.0, "D60") == "Aries"          # part 0
    # 15.0 deg Aries: part 30 -> (0+30)%12 = 6 -> Libra.
    assert varga_sign(15.0, "D60") == "Libra"
    # 29.9 deg Cancer (lon 119.9): part 59 -> (3+59)%12 = 2 -> Gemini.
    assert varga_sign(119.9, "D60") == "Gemini"


# --- Varga deep-dive block ---

def test_varga_deep_block_for_career_d10():
    chart = _chart()
    block = format_varga_deep_for_prompt(chart, "D10", "career")
    # Lagna 10.0 deg Aries -> D10 part 3, odd sign starts from itself -> Cancer lagna.
    assert "DIVISIONAL DEEP-DIVE" in block and "D10" in block
    assert "D10 lagna: Cancer" in block
    # The D10 10th from Cancer is Aries.
    assert "is Aries" in block


def test_varga_deep_unknown_varga_empty():
    assert format_varga_deep_for_prompt(_chart(), "D1", "career") == ""
    assert format_varga_deep_for_prompt(_chart(), "D3", "siblings") == ""


# --- Panchanga ---

def test_tithi_paksha_and_names():
    # Moon 12 deg ahead of Sun -> 2nd tithi, Shukla paksha.
    name, nature = tithi_of(0.0, 12.5)
    assert name == "Shukla Dwitiya"
    # Moon 175 deg ahead -> inside Purnima (index 14, 168-180 deg); at exactly 180 the
    # full moon has ended and Krishna Pratipada begins.
    assert tithi_of(0.0, 175.0)[0] == "Shukla Purnima"
    assert tithi_of(0.0, 180.0)[0] == "Krishna Pratipada"
    # Moon 355 deg ahead -> Amavasya.
    assert tithi_of(10.0, 5.0)[0] == "Krishna Amavasya"
    assert nature


def test_yoga_and_karana_and_vara():
    assert yoga_of(0.0, 0.0) == "Vishkambha"          # sum 0 -> first yoga
    assert karana_of(0.0, 3.0) == "Kimstughna"        # first half-tithi
    assert karana_of(0.0, 9.0) == "Bava"              # second half-tithi
    day, lord = vara_of("2001-07-29")                  # a Sunday
    assert day == "Sunday" and lord == "Sun"


# --- Indu Lagna ---

def test_indu_lagna_aries_lagna_scorpio_moon():
    chart = _chart()
    il = indu_lagna(chart)
    # 9th from Aries = Sagittarius -> Jupiter (10 kalas); 9th from Scorpio = Cancer ->
    # Moon (16 kalas). 26 % 12 = 2 -> 2nd sign counted inclusively from Scorpio =
    # Sagittarius.
    assert il is not None and il.sign == "Sagittarius"
    assert il.house_from_lagna == 9
    block = format_indu_lagna_for_prompt(il)
    assert "INDU LAGNA" in block and "Sagittarius" in block
