"""
Famous-chart outcome benchmark — scores the timing engines against documented lives.

Skips entirely when no fixtures exist (they cost Prokerala credits; fetch once with
scripts/build_famous_fixtures.py --confirm). With fixtures present it prints a scorecard
(run with -s) and enforces only a CATASTROPHIC-regression floor — the benchmark's job is
to measure calibration changes (before/after deltas), not to gate CI on astrology.

Scoring protocol (per documented event): stand the engine at Jan 1 four years BEFORE the
event year (so the event is genuinely in its future), take its top-3 windows by score,
and count a hit when any of them overlaps the event year.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from models.chart import BirthData
from services.career_timing import build_career_timing
from services.marriage_timing import build_marriage_timing
from services.rule_engine.engine import run_rule_engine
from utils.chart_normalizer import normalize_prokerala_response

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "famous"
_FIXTURES = sorted(FIXTURES_DIR.glob("*.json")) if FIXTURES_DIR.exists() else []

pytestmark = pytest.mark.skipif(
    not _FIXTURES, reason="no famous-chart fixtures (see scripts/build_famous_fixtures.py)"
)

_ENGINES = {"marriage": build_marriage_timing, "career_peak": build_career_timing}


def _load(path: Path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    c = doc["candidate"]
    dt = c["datetime"]
    birth = BirthData(date=dt[:10], time=dt[11:16], latitude=c["latitude"],
                      longitude=c["longitude"], timezone="UTC", place_name=c["place"])
    chart = normalize_prokerala_response(doc["raw"], f"famous-{c['slug']}", birth)
    return c, chart


def _top3_hit(windows, year: int) -> bool:
    strong = [w for w in windows if w.score >= 2.0] or windows
    top3 = sorted(strong, key=lambda w: w.score, reverse=True)[:3]
    return any(
        w.start and w.end and w.start.year <= year <= w.end.year for w in top3
    )


def _score_all():
    results = {k: {"hits": 0, "total": 0, "detail": []} for k in _ENGINES}
    for path in _FIXTURES:
        c, chart = _load(path)
        rules = run_rule_engine(chart)
        for ev in c.get("events", []):
            engine = _ENGINES.get(ev["type"])
            if engine is None:
                continue
            year = int(ev["year"])
            vantage = datetime(year - 4, 1, 1, tzinfo=timezone.utc)
            windows = engine(chart, rules, vantage, horizon_years=10)
            hit = _top3_hit(windows, year)
            r = results[ev["type"]]
            r["total"] += 1
            r["hits"] += int(hit)
            r["detail"].append(f"{c['slug']} {ev['type']} {year}: {'HIT' if hit else 'miss'}")
    return results


def test_famous_chart_scorecard():
    results = _score_all()
    print("\n=== FAMOUS-CHART BENCHMARK ===")
    any_scored = False
    for kind, r in results.items():
        if not r["total"]:
            continue
        any_scored = True
        rate = r["hits"] / r["total"]
        print(f"{kind}: {r['hits']}/{r['total']} ({rate:.0%})")
        for line in r["detail"]:
            print("  ", line)
        # Catastrophic floor only, and only with a meaningful sample.
        if r["total"] >= 5:
            assert rate >= 0.3, (
                f"{kind} hit-rate collapsed to {rate:.0%} — a calibration change likely "
                f"broke the timing engines; compare against the last committed scorecard."
            )
    assert any_scored, "fixtures present but no scoreable events found"
