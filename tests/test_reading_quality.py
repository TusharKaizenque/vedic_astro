"""Deterministic reading-quality gates + prompt-assembly floor guarantees."""
from services.reading_quality import quality_issues

GOOD = """**In plain language**
Your work life gains real momentum between March and September 2027, when the period that
governs your professional rise becomes active. You are built for demanding, technical work
and tend to earn trust slowly and keep it. The friction you feel with authority early in
this phase eases once responsibility lands formally on you.

**The astrology behind this**
Saturn, your 10th and 11th lord, is well placed in Taurus in the 2nd house, and the Sun as
career karaka is supported in the 4th. The 10th house carries 30 Sarvashtakavarga bindus —
a strong foundation. The Venus antardasha beginning March 2027 activates your 10th lord per
Brihat Parashara Hora Shastra."""


def test_good_reading_passes():
    assert quality_issues(GOOD, timing_expected=True) == []


def test_leaked_block_header_flagged():
    bad = GOOD + "\n[VERDICT — career]\nDirection: FAVOURABLE"
    issues = quality_issues(bad)
    assert any("leaked" in i for i in issues)


def test_barnum_filler_flagged():
    bad = GOOD.replace("You are built for demanding, technical work",
                       "Life has its ups and downs")
    assert any("Barnum" in i for i in quality_issues(bad))


def test_jargon_in_plain_section_flagged():
    bad = GOOD.replace("You are built for demanding, technical work",
                       "Saturn and Mars and Rahu make you disciplined")
    assert any("jargon" in i for i in quality_issues(bad))


def test_missing_sections_flagged():
    issues = quality_issues("Just some text with no sections.")
    assert any("In plain language" in i for i in issues)


def test_undated_timing_answer_flagged():
    undated = GOOD.replace("between March and September 2027", "soon") \
                  .replace("beginning March 2027", "in the coming period") \
                  .replace("2027", "")
    assert any("no dated window" in i for i in quality_issues(undated, timing_expected=True))


def test_internal_numbers_flagged():
    bad = GOOD + "\nThe supporting factors give a margin of 0.415 and 60% grounded."
    assert any("numbers leaked" in i.lower() for i in quality_issues(bad))


# --- Prompt assembly floors -----------------------------------------------------------

def test_prompt_builder_floors():
    """The client card must sit near the chart, and the last exchange must survive even
    when the evidence sections are fat — the two personalization floors."""
    from models.chart import BirthData, DashaData, HouseData, NormalizedChart, PlanetPosition
    from models.intent import IntentCategory, IntentEntities, IntentResult
    from models.memory import UserMemoryDocument, UserPersonalContext
    from services import prompt_builder
    from utils.astro_constants import SIGN_RULERS, ZODIAC_SIGNS

    def _p(name, lon, sign, house):
        return PlanetPosition(planet=name, longitude=lon, sign=sign, house=house,
                              nakshatra="", nakshatra_pada=1, is_retrograde=False,
                              degree_in_sign=lon % 30)

    chart = NormalizedChart(
        user_id="t", birth_data=BirthData(date="2000-01-01", time="12:00", latitude=0.0,
                                          longitude=0.0, timezone="UTC", place_name="x"),
        lagna_sign="Aries", lagna_degree=5.0, moon_sign="Taurus", sun_sign="Leo",
        nakshatra="", nakshatra_pada=1,
        planets={"Sun": _p("Sun", 125.5, "Leo", 5), "Moon": _p("Moon", 35.0, "Taurus", 2)},
        houses={i: HouseData(house_number=i, sign=ZODIAC_SIGNS[(i - 1) % 12],
                             lord=SIGN_RULERS[ZODIAC_SIGNS[(i - 1) % 12]], degree=0)
                for i in range(1, 13)},
        dasha=DashaData(maha_dasha_lord="Venus", maha_dasha_start="", maha_dasha_end="",
                        antar_dasha_lord="Sun", antar_dasha_start="", antar_dasha_end=""),
    )
    memory = UserMemoryDocument(
        user_id="t",
        personal_context=UserPersonalContext(occupation="software engineer",
                                             relationship_status="single"),
    )
    long_reading = "A previous long reading. " * 400   # ~2k tokens — must be trimmed, not dropped
    history = [
        {"role": "user", "content": "how is my career?"},
        {"role": "assistant", "content": long_reading},
    ]
    intent = IntentResult(intent=IntentCategory.TOPIC_READING,
                          entities=IntentEntities(topics=["career"]))
    messages = prompt_builder.build(
        "and what about wealth?", intent, chart, None, None, [],
        memory, [], history,
    )
    context = "\n".join(m["content"] for m in messages if m["role"] == "system")
    assert "software engineer" in context          # client card survived
    # History floor: the assistant turn is present (possibly trimmed) — never amnesia.
    assistant_turns = [m for m in messages if m["role"] == "assistant"]
    assert assistant_turns and "A previous long reading." in assistant_turns[0]["content"]
    # And it was trimmed to the per-turn cap, not included whole.
    assert len(assistant_turns[0]["content"]) < len(long_reading)


def test_sanitize_style_removes_dashes():
    from services.reading_quality import sanitize_style
    assert sanitize_style("growth — and change — arrives") == "growth, and change, arrives"
    assert sanitize_style("strong—willed") == "strong, willed"
    assert sanitize_style("Mar 2027 – Sep 2027") == "Mar 2027 - Sep 2027"
    assert "—" not in sanitize_style("a — b — c — d")
    assert sanitize_style("") == ""
