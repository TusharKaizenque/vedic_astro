"""
Global Transit Calendar + Jupiter–Saturn double transit.

K.N. Rao's classical month-selector: an event fructifies in the month when BOTH Jupiter
and Saturn simultaneously influence (occupy or aspect, sign-level graha drishti) the
event's house or its lord. Previously the system only NAMED this rule as boilerplate in
every reading; this module actually computes it.

Sign-level transit positions are USER-INDEPENDENT, so one Prokerala planet-position call
per month (sampled on the 15th, reference coordinates Ujjain) is cached in a global Mongo
collection and shared by every user forever — the cost amortizes to ~zero. Fetches per
request are capped so a long window can't burn credits in one go; uncovered months are
simply not claimed.

Sign-level aspects used (whole-sign, classical):
  Jupiter: 1 (occupation), 5, 7, 9   |   Saturn: 1 (occupation), 3, 7, 10
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from database.mongodb import get_db
from services import chart_service
from services.transit_engine import parse_transit_positions
from utils.astro_constants import ZODIAC_SIGNS

logger = logging.getLogger(__name__)

# Ujjain — the classical Indian reference meridian. Sign-level positions of Jupiter/Saturn
# do not depend on the observer's location.
_REF_LAT, _REF_LON = 23.1765, 75.7885
_MAX_FETCH_PER_REQUEST = 6
# Double-transit month precision only matters for the NEAR future: beyond this horizon
# the dasha window alone is the honest answer, and fetching 12+ far-future months per
# question tripped Prokerala's 429 rate limit (which then broke the same request's
# user-facing gochara fetch).
_MAX_HORIZON_MONTHS = 72

_JUP_DRISHTI = (0, 4, 6, 8)     # offsets from own sign: 1st, 5th, 7th, 9th
_SAT_DRISHTI = (0, 2, 6, 9)     # 1st, 3rd, 7th, 10th


def _collection():
    return get_db()["transit_calendar"]


def _month_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m")


def month_range(start: datetime, end: datetime, cap: int = 36) -> list[str]:
    """Inclusive list of YYYY-MM keys from start to end, bounded by cap."""
    out = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month) and len(out) < cap:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


async def sign_calendar(months: list[str]) -> dict[str, dict[str, str]]:
    """{YYYY-MM -> {planet -> sign}} from the global cache, lazily fetching at most
    _MAX_FETCH_PER_REQUEST missing months (30 Prokerala credits each, cached forever)."""
    if not months:
        return {}
    result: dict[str, dict[str, str]] = {}
    try:
        cursor = _collection().find({"month": {"$in": months}})
        async for doc in cursor:
            result[doc["month"]] = doc.get("positions", {})
    except Exception:
        logger.exception("Transit calendar read failed")
        return result
    missing = [m for m in months if m not in result][:_MAX_FETCH_PER_REQUEST]
    for i, month in enumerate(missing):
        if i:
            await asyncio.sleep(0.7)   # pace the batch under Prokerala's per-minute limit
        try:
            y, mo = int(month[:4]), int(month[5:7])
            raw = await chart_service.fetch_transit_positions(
                datetime(y, mo, 15, tzinfo=timezone.utc), _REF_LAT, _REF_LON
            )
            positions = parse_transit_positions(raw)
            if not positions:
                # Empty result usually means the API refused (rate limit) — stop
                # hammering; the cache fills lazily across future requests instead.
                logger.warning("Transit calendar: empty fetch for %s — stopping batch", month)
                break
            await _collection().update_one(
                {"month": month}, {"$set": {"positions": positions}}, upsert=True
            )
            result[month] = positions
        except Exception:
            logger.exception("Transit calendar fetch failed for %s — stopping batch", month)
            break
    return result


def _touches(sign: str, targets: set[int], drishti: tuple[int, ...]) -> bool:
    if sign not in ZODIAC_SIGNS:
        return False
    idx = ZODIAC_SIGNS.index(sign)
    return any((idx + off) % 12 in targets for off in drishti)


def double_transit_months(
    calendar: dict[str, dict[str, str]], target_sign_indices: set[int]
) -> list[str]:
    """Months where Jupiter AND Saturn each occupy/aspect at least one target sign."""
    hits = []
    for month in sorted(calendar):
        pos = calendar[month]
        if _touches(pos.get("Jupiter", ""), target_sign_indices, _JUP_DRISHTI) and \
           _touches(pos.get("Saturn", ""), target_sign_indices, _SAT_DRISHTI):
            hits.append(month)
    return hits


def _fmt_months(months: list[str]) -> str:
    """Compress consecutive YYYY-MM keys into human ranges: 'Oct 2027 – Jan 2028, Jun 2028'."""
    if not months:
        return ""
    def _dt(k: str) -> datetime:
        return datetime(int(k[:4]), int(k[5:7]), 1)
    runs: list[tuple[datetime, datetime]] = []
    run_start = prev = _dt(months[0])
    for k in months[1:]:
        cur = _dt(k)
        if (cur.year - prev.year) * 12 + (cur.month - prev.month) == 1:
            prev = cur
            continue
        runs.append((run_start, prev))
        run_start = prev = cur
    runs.append((run_start, prev))
    parts = []
    for s, e in runs:
        parts.append(s.strftime("%b %Y") if s == e
                     else f"{s.strftime('%b %Y')} to {e.strftime('%b %Y')}")
    return ", ".join(parts)


async def double_transit_note(
    chart, windows, topic_houses: list[int], now: datetime
) -> str:
    """Compute the double-transit months inside the best upcoming window and return a
    prompt line naming them (or '' when nothing/no data). Targets = the topic house
    sign(s) from the lagna + the main house lord's natal sign."""
    if not windows or not topic_houses:
        return ""
    from utils.astro_constants import SIGN_RULERS
    if chart.lagna_sign not in ZODIAC_SIGNS:
        return ""
    lagna_idx = ZODIAC_SIGNS.index(chart.lagna_sign)
    targets: set[int] = set()
    for h in topic_houses[:2]:
        house_idx = (lagna_idx + h - 1) % 12
        targets.add(house_idx)
        lord = SIGN_RULERS.get(ZODIAC_SIGNS[house_idx], "")
        lord_pos = chart.planets.get(lord)
        if lord_pos and lord_pos.sign in ZODIAC_SIGNS:
            targets.add(ZODIAC_SIGNS.index(lord_pos.sign))
    best = max(windows, key=lambda w: w.score)
    start = max(best.start or now, now)
    end = best.end or start
    # Skip far-future windows entirely: month-level double-transit precision a decade
    # out is astrologically meaningless and burns API quota.
    months_ahead = (start.year - now.year) * 12 + (start.month - now.month)
    if months_ahead > _MAX_HORIZON_MONTHS:
        return ""
    months = month_range(start, end, cap=24)
    calendar = await sign_calendar(months)
    if not calendar:
        return ""
    hits = double_transit_months(calendar, targets)
    covered = len(calendar)
    if not hits:
        return (f"[DOUBLE TRANSIT] Within the most likely window, no month with the classical "
                f"Jupiter+Saturn double transit on the topic house/lord was found in the "
                f"{covered} month(s) checked — present the window without naming an exact month.")
    return (f"[DOUBLE TRANSIT — computed] Within the most likely window, Jupiter and Saturn "
            f"BOTH influence the topic house/lord (the classical month-selector) during: "
            f"{_fmt_months(hits)}. Name these as the strongest month(s).")
