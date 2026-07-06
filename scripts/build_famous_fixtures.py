"""
Fetch famous-chart fixtures for the outcome benchmark (ONE-TIME Prokerala spend).

    python scripts/build_famous_fixtures.py --confirm            # all candidates
    python scripts/build_famous_fixtures.py --confirm --only obama,jobs

Each candidate costs ~330 credits (planet-position 30 + kundli/advanced 300); all 8
candidates ≈ 2,640 credits. Fixtures are written to tests/fixtures/famous/<slug>.json and
should be COMMITTED — they are fetched once, ever. Candidates whose fixture file already
exists are skipped automatically.

BEFORE running: verify each candidate's birth data in data/famous_charts.json against
Astro-Databank (the file carries verify_note flags — two entries have known historical
timezone traps). Bad birth data poisons the benchmark permanently.

Calls the endpoints directly (not fetch_full_chart) because historical charts need raw
LMT/era UTC offsets that ZoneInfo can't express.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.chart_service import _call_prokerala, _get_prokerala_token   # noqa: E402

FIXTURES_DIR = ROOT / "tests" / "fixtures" / "famous"
DATA_FILE = ROOT / "data" / "famous_charts.json"


async def fetch_one(c: dict, token: str) -> dict:
    params = {
        "ayanamsa": 1,
        "coordinates": f"{c['latitude']},{c['longitude']}",
        "datetime": c["datetime"],
    }
    planets = await _call_prokerala("planet-position", params, token)
    kundli = await _call_prokerala("kundli/advanced", params, token)
    merged = {**planets.get("data", planets)}
    kd = kundli.get("data", kundli)
    merged["dasha_periods"] = kd.get("dasha_periods", [])
    merged["dasha_balance"] = kd.get("dasha_balance", {})
    merged.setdefault("yoga_details", kd.get("yoga_details", []))
    merged.setdefault("nakshatra", kd.get("nakshatra_details", {}))
    return merged


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--confirm", action="store_true",
                    help="acknowledge the Prokerala credit spend and verified birth data")
    ap.add_argument("--only", default="", help="comma-separated slugs")
    args = ap.parse_args()

    candidates = json.loads(DATA_FILE.read_text(encoding="utf-8"))["charts"]
    if args.only:
        wanted = {s.strip() for s in args.only.split(",")}
        candidates = [c for c in candidates if c["slug"] in wanted]
    pending = [c for c in candidates if not (FIXTURES_DIR / f"{c['slug']}.json").exists()]
    if not pending:
        print("All requested fixtures already exist — nothing to fetch.")
        return
    est = len(pending) * 330
    print(f"{len(pending)} chart(s) to fetch — estimated {est} Prokerala credits.")
    for c in pending:
        note = f"  [VERIFY: {c['verify_note']}]" if c.get("verify_note") else ""
        print(f"  - {c['slug']}: {c['name']} ({c['rodden']}){note}")
    if not args.confirm:
        print("\nRe-run with --confirm after verifying birth data against Astro-Databank.")
        return

    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    token = await _get_prokerala_token()
    for c in pending:
        print(f"Fetching {c['slug']} ...")
        raw = await fetch_one(c, token)
        if not raw.get("dasha_periods"):
            print(f"  WARNING: no dasha_periods for {c['slug']} — NOT saving (check data)")
            continue
        out = {"candidate": c, "raw": raw}
        (FIXTURES_DIR / f"{c['slug']}.json").write_text(
            json.dumps(out, indent=1, default=str), encoding="utf-8")
        print(f"  saved tests/fixtures/famous/{c['slug']}.json")
    print("Done. Commit the fixtures and run: pytest tests/test_famous_charts.py -s")


if __name__ == "__main__":
    asyncio.run(main())
