import asyncio
import json
import logging
from collections.abc import AsyncGenerator

from fastapi import APIRouter
from sse_starlette.sse import EventSourceResponse

from models.response import ChatRequest
from services import (
    chart_service, coverage, faithfulness, gap_logger, intent_classifier, memory_service,
    prompt_builder, synthesis_service,
)
from services.chart_signatures import select_signatures
from services.retrieval import retrieval_service
from services.rule_engine.engine import run_rule_engine
from services.rule_engine.strength_engine import compute_all_strengths
from services.topic_pipeline import analyze_topics
from services.life_overview import build_life_overview, format_life_overview_for_prompt
from services.spouse_engine import build_spouse_profile, format_spouse_profile_for_prompt
from services.marriage_timing import build_marriage_timing, format_marriage_timing_for_prompt
from services.wealth_timing import build_wealth_timing, format_wealth_timing_for_prompt
from services.career_timing import build_career_timing, format_career_timing_for_prompt
from services import (
    placement_focus, postdiction, reading_quality, remedies, sp_timing, topic_timing,
    transit_calendar,
)
from services.transit_engine import (
    gochara_report, parse_transit_positions, resolve_transit_date,
)
from utils.astro_constants import TOPIC_HOUSE_MAP
from services.dasha_analyzer import analyze_projected_dasha
from services.dasha_projection import project_dasha, project_from_tree
from datetime import datetime, timezone

logger = logging.getLogger(__name__)
router = APIRouter()

# Hold strong refs to fire-and-forget tasks so the event loop can't GC them mid-flight.
_background_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _build_transit_report(chart, target, topic_bundles):
    """Fetch transit positions for the target date and compute a gochara report."""
    try:
        raw = await chart_service.fetch_transit_positions(
            target, chart.birth_data.latitude, chart.birth_data.longitude
        )
        positions = parse_transit_positions(raw)
        if not positions:
            return None
        topic_houses = (
            topic_bundles[0].significators.primary_houses if topic_bundles else []
        )
        dasha_lords = [chart.dasha.maha_dasha_lord, chart.dasha.antar_dasha_lord]
        return gochara_report(chart, positions, target.strftime("%Y"), topic_houses, dasha_lords)
    except Exception:
        logger.exception("Transit report build failed")
        return None


def _build_future_dasha(chart, rules, strengths, target, topic_bundles):
    """Resolve the dasha period active at the target date and read it for topic #1.
    Prokerala's stored tree is AUTHORITATIVE; local Vimshottari arithmetic is only the
    fallback for charts whose tree is missing or doesn't reach the target."""
    try:
        if not topic_bundles:
            return ""
        proj = project_from_tree(
            chart, target, current_antar=chart.dasha.antar_dasha_lord
        ) or project_dasha(
            chart.dasha.maha_dasha_lord, chart.dasha.maha_dasha_start, target,
            current_antar=chart.dasha.antar_dasha_lord,
        )
        b = topic_bundles[0]
        return analyze_projected_dasha(
            chart, rules, strengths, b.topic,
            b.significators.primary_houses, b.significators.karaka_planets, proj,
        )
    except Exception:
        logger.exception("Future dasha projection failed")
        return ""


@router.post("/{user_id}")
async def chat(user_id: str, request: ChatRequest):
    async def event_generator() -> AsyncGenerator[dict, None]:
        full_response = ""
        completed = False
        persist = False           # only a genuine, successfully-synthesized reading is saved
        required_signatures = []  # very-high + high signatures the narration must cover
        _pending_predictions: list[tuple[str, str]] = []  # (topic, dated statement) surfaced
        try:
            history = await memory_service.get_conversation_history(user_id, request.session_id)
            # A bare greeting / thanks gets a warm conversational reply — never a forced chart
            # reading. Short-circuit before the (LLM) classifier and the whole analysis pipeline.
            # (Not persisted: a canned greeting isn't a reading and would just clutter history.)
            if intent_classifier.is_smalltalk(request.message):
                reply = (
                    "Hello! I'm here to read your Vedic birth chart. Ask me about your career, "
                    "wealth, marriage, health, or your life as a whole — or anything specific "
                    "you're wondering about, and I'll give you a grounded reading."
                )
                yield {"data": json.dumps({"type": "content", "content": reply})}
                yield {"data": json.dumps({"type": "done"})}
                completed = True
                return
            intent = await intent_classifier.classify_intent(request.message, history)
            chart = await chart_service.get_chart(user_id) if intent.requires_chart else None
            # The question needs a chart but none exists — guide the user instead of
            # silently answering from generic knowledge (which reads as a wrong/vague reply).
            if intent.requires_chart and chart is None:
                yield {"data": json.dumps({"type": "content", "content": (
                    "I don't have your birth chart yet. Please generate it first by sharing your "
                    "birth date, exact time, and place — then I can give you an accurate reading."
                )})}
                yield {"data": json.dumps({"type": "done"})}
                return
            rules = run_rule_engine(chart) if chart else None
            # Multi-topic deterministic pipeline: per topic → significators → retrieval →
            # reasoning report → verdict → dasha timing → deeper structure. The verdict is
            # computed deterministically (classical strength), so the LLM only narrates it.
            topic_bundles = None
            chunks = []
            transit_report = None
            future_dasha = ""
            life_overview_text = ""
            spouse_text = ""
            marriage_timing_text = ""
            wealth_timing_text = ""
            career_timing_text = ""
            generic_timing_text = ""
            sp_timing_text = ""
            placement_text = ""
            remedies_text = ""
            # SP mode toggle: explicit request flag OR an "sp mode"/"[sp]" token in the
            # message. Opt-in only — it adds the Shukla-Pal EOC scoring block on top of
            # (not instead of) the normal deterministic pipeline.
            _sp_mode = request.sp_mode or sp_timing.is_sp_request(request.message)
            # A pure continuation ("tell me more") carries no framing of its own — resolve the
            # answer mode against the substantive question it continues, so the reading doesn't
            # silently flip from descriptive/overview back to a default verdict on a follow-up.
            mode_msg = request.message
            if intent_classifier.is_continuation(request.message):
                for _t in reversed(history):
                    _c = str(_t.get("content", ""))
                    if _t.get("role") == "user" and not intent_classifier.is_continuation(_c) \
                            and not intent_classifier.is_smalltalk(_c):
                        mode_msg = _c
                        break
            # Client memory FIRST — the deterministic engines are gated on it (e.g. never
            # predict a marriage date for someone who told us they are married).
            memory, summaries = await asyncio.gather(
                memory_service.get_user_memory(user_id),
                memory_service.get_session_summaries(user_id, request.message),
            )
            _rel = ((memory.personal_context.relationship_status or "")
                    if memory else "").lower()
            _already_married = "marri" in _rel and "unmarri" not in _rel

            # If the previous turn asked a postdiction and this message answers it,
            # record the outcome — each one is a data point in the accuracy corpus
            # (and two denials trigger the birth-time-doubt hedge in the client card).
            _pd_outcome = postdiction.detect_outcome(request.message)
            if _pd_outcome and history:
                _spawn(memory_service.resolve_asked_postdiction(user_id, _pd_outcome))

            def _best_window_statement(windows) -> str:
                if not windows:
                    return ""
                best = max(windows, key=lambda w: w.score)
                sd = best.start.strftime("%b %Y") if best.start else "?"
                ed = best.end.strftime("%b %Y") if best.end else "?"
                return f"most likely {sd} to {ed} ({best.maha_lord} MD / {best.antar_lord} AD)"

            if chart and rules:
                strengths = compute_all_strengths(chart)
                # A broad life-overview answer LEADS with whole-chart themes; the per-domain
                # "LEAD with this window / this description" answer-modes below would fight it
                # for the opening, so they are suppressed while overview mode is active.
                _overview = intent_classifier.is_life_overview_query(mode_msg)
                # Broad life questions → whole-chart synthesis across all domains.
                if _overview:
                    overview = build_life_overview(
                        chart, rules, strengths, datetime.now(timezone.utc)
                    )
                    life_overview_text = format_life_overview_for_prompt(overview)
                    # The strongly-supported signatures (very-high + high) MUST appear in the
                    # reading (coverage backstop); a dropped one triggers a continuation.
                    required_signatures = [
                        s for s in select_signatures(overview.signatures)
                        if s.confidence in ("very high", "high")
                    ]
                    # Use all prominent domains (already capped at 4 upstream) so the grounded
                    # bundles match the breadth the overview leads with — don't re-narrow to 3.
                    prominent = [t for t, _ in overview.prominent_domains]
                    topic_bundles = await analyze_topics(
                        intent, chart, rules, strengths, request.message, topics=prominent
                    )
                else:
                    topic_bundles = await analyze_topics(
                        intent, chart, rules, strengths, request.message
                    )
                # Record any ungrounded factors so KB growth is data-driven (fire-and-forget).
                for _b in topic_bundles:
                    if _b.report:
                        _spawn(gap_logger.log_gaps(_b.report, _b.significators, _b.topic))
                # Deep, individualized spouse portrait when the question touches marriage.
                _is_marriage = not _overview and any(
                    _b.topic in {"marriage", "spouse", "relationship", "partner", "love"}
                    for _b in topic_bundles
                )
                _now = datetime.now(timezone.utc)

                async def _with_double_transit(text: str, windows, houses: list[int]) -> str:
                    """Append the computed Jupiter+Saturn double-transit months (the classical
                    month-selector) for the best window. Best-effort: '' notes never break."""
                    if not text or not windows:
                        return text
                    try:
                        note = await transit_calendar.double_transit_note(
                            chart, windows, houses, _now
                        )
                        return text + ("\n" + note if note else "")
                    except Exception:
                        logger.exception("Double transit computation failed")
                        return text

                if _is_marriage:
                    spouse_text = format_spouse_profile_for_prompt(
                        build_spouse_profile(chart, rules, strengths)
                    )
                    # Marriage timing windows — for "when/will" questions (not pure spouse
                    # descriptions), and NEVER for a user who told us they are married:
                    # predicting a wedding date for a married client is the fastest way to
                    # read as a machine that remembers nothing.
                    if (not intent_classifier.is_descriptive_query(mode_msg)
                            and not _already_married):
                        _m_windows = build_marriage_timing(
                            chart, rules, _now, strengths=strengths
                        )
                        marriage_timing_text = await _with_double_transit(
                            format_marriage_timing_for_prompt(_m_windows, _now),
                            _m_windows, [7],
                        )
                        if marriage_timing_text and _m_windows:
                            _pending_predictions.append(
                                ("marriage", _best_window_statement(_m_windows)))
                # Wealth-timing — only for wealth/money questions that ask WHEN (timing signal),
                # so it never bloats a plain "am I wealthy" reading or touches its verdict.
                _is_wealth = not _overview and any(
                    _b.topic in {"wealth", "finance", "money", "income"} for _b in topic_bundles)
                _wants_timing = (intent.requires_transits or intent.entities.time_references)
                if _is_wealth and _wants_timing:
                    _w_windows = build_wealth_timing(chart, rules, _now, strengths=strengths)
                    wealth_timing_text = await _with_double_transit(
                        format_wealth_timing_for_prompt(_w_windows, _now), _w_windows, [2, 11],
                    )
                    if wealth_timing_text and _w_windows:
                        _pending_predictions.append(
                            ("wealth", _best_window_statement(_w_windows)))
                # Career-timing — only for career questions that ask WHEN (same orthogonal gate).
                _is_career = not _overview and any(
                    _b.topic in {"career", "profession", "job", "business"} for _b in topic_bundles)
                if _is_career and _wants_timing:
                    _c_windows = build_career_timing(chart, rules, _now, strengths=strengths)
                    career_timing_text = await _with_double_transit(
                        format_career_timing_for_prompt(_c_windows, _now), _c_windows, [10],
                    )
                    if career_timing_text and _c_windows:
                        _pending_predictions.append(
                            ("career", _best_window_statement(_c_windows)))
                # GENERALIZED timing — every other TOPIC_HOUSE_MAP topic (children, education,
                # property, foreign, health, ...) gets the same dasha-window machinery instead
                # of falling back to a today's-sky transit read for a WHEN question.
                if (_wants_timing and not _overview and not marriage_timing_text
                        and not wealth_timing_text and not career_timing_text):
                    for _b in topic_bundles:
                        _t = _b.topic
                        if _t not in TOPIC_HOUSE_MAP:
                            continue
                        _g_sig = topic_timing.generic_significators(chart, rules, _t)
                        _g_windows = topic_timing.build_topic_timing(
                            chart, rules, _g_sig, _now, strengths=strengths
                        )
                        _g_header = (
                            f"[{_t.upper()} TIMING — the dasha periods that activate {_t} "
                            "(deterministic; the antardasha is the trigger; a listed "
                            "pratyantardasha narrows it to months). Present the MOST LIKELY "
                            "window first with its date range and WHY.]"
                        )
                        generic_timing_text = topic_timing.format_topic_timing_for_prompt(
                            _g_windows, _now, _g_header
                        )
                        if generic_timing_text:
                            generic_timing_text = await _with_double_transit(
                                generic_timing_text, _g_windows,
                                TOPIC_HOUSE_MAP.get(_t, [])[:2],
                            )
                            if _g_windows:
                                _pending_predictions.append(
                                    (_t, _best_window_statement(_g_windows)))
                        break
                # SP MODE (opt-in): Shukla-Pal Event Occurrence Chance — dasha promise x/4
                # times transit promise y/11 with the 65/35 weighting. Runs for the first
                # topic that has a house mapping; overview questions are excluded (SP is a
                # single-event timing technique, not a life-reading one).
                if _sp_mode and not _overview:
                    for _b in topic_bundles:
                        if _b.topic not in TOPIC_HOUSE_MAP:
                            continue
                        try:
                            _sp_result = await sp_timing.build_sp_timing(
                                chart, rules, _b.topic, _now
                            )
                            sp_timing_text = sp_timing.format_sp_for_prompt(_sp_result)
                        except Exception:
                            logger.exception("SP timing failed for topic %s", _b.topic)
                        break
                # Asked-about placements ("what does my Saturn / 10th house mean") get a
                # dedicated dossier — these questions used to collapse into a generic
                # topic reading that often never mentioned the asked-about planet.
                if intent.entities.planets or intent.entities.houses:
                    placement_text = placement_focus.build_placement_block(
                        chart, rules, intent.entities.planets, intent.entities.houses
                    )
                # Grounded remedies — only when asked, only from detected afflictions.
                if remedies.wants_remedies(request.message):
                    remedies_text = remedies.build_remedies_block(
                        rules, [getattr(_b, "assessment", None) for _b in topic_bundles]
                    )
                # For timing / future-dated questions: gochara transits + forward dasha.
                if intent.requires_transits or intent.entities.time_references:
                    target = resolve_transit_date(
                        intent.entities.time_references, datetime.now(timezone.utc)
                    )
                    transit_report = await _build_transit_report(chart, target, topic_bundles)
                    future_dasha = _build_future_dasha(
                        chart, rules, strengths, target, topic_bundles
                    )
            else:
                # No chart (general astrology): retrieve raw KB for the fallback path.
                chunks = await retrieval_service.retrieve(
                    intent, None, chart, request.message, rules
                )
            # Predictions on record for the active topics — injected into the client card so
            # the narrator never quietly contradicts what this user was told before.
            predictions = await memory_service.get_predictions(
                user_id, [b.topic for b in (topic_bundles or [])],
            )
            # FIRST consultation → postdiction onboarding: close the reading by naming one
            # confident PAST-period indication and asking whether it happened. Confirmed →
            # trust + track record; denied → birth-time doubt signal. Zero API cost.
            postdiction_text = ""
            if (chart and rules and not history
                    and not await memory_service.has_postdictions(user_id)):
                _pds = postdiction.build_postdictions(
                    chart, rules, datetime.now(timezone.utc)
                )
                if _pds:
                    postdiction_text = postdiction.format_postdictions_for_prompt(_pds)
                    for _pd in _pds:
                        _spawn(memory_service.save_postdiction(
                            user_id, _pd.topic, _pd.statement))
            descriptive = intent_classifier.is_descriptive_query(mode_msg)
            # A "when …" question must LEAD with the time window, not bury it after a
            # description of what the area of life will be like.
            timing_lead = intent_classifier.is_timing_question(mode_msg)
            messages = prompt_builder.build(
                request.message, intent, chart, rules, topic_bundles, chunks,
                memory, summaries, history, transit_report, future_dasha, descriptive,
                life_overview_text, spouse_text, marriage_timing_text, wealth_timing_text,
                career_timing_text, timing_lead, generic_timing=generic_timing_text,
                predictions=predictions, placement=placement_text, remedies=remedies_text,
                postdictions=postdiction_text, sp_timing=sp_timing_text,
            )
            async for token in synthesis_service.stream_response(messages):
                # Deterministic style contract (no em/en dashes) enforced in code — the
                # model imitates the dashes of its internal blocks despite instructions.
                token = reading_quality.sanitize_style(token)
                full_response += token
                yield {"data": json.dumps({"type": "content", "content": token})}
            # If synthesis failed, it streamed a user-facing error sentinel (already shown to
            # the user). Don't treat that as a reading: skip the coverage addendum and the
            # faithfulness check, and don't persist it as conversation history.
            synthesis_failed = synthesis_service.is_error_reply(full_response)
            # Coverage guarantee: if a very-high signature was dropped from the narration,
            # stream a short continuation so a strongly-indicated theme is never omitted.
            if required_signatures and full_response and not synthesis_failed:
                missing = coverage.missing_signatures(full_response, required_signatures)
                if missing:
                    logger.info("Coverage: continuing for %d dropped signature(s): %s",
                                len(missing), [s.label for s in missing])
                    addendum = await coverage.generate_addendum(missing)
                    if addendum:
                        block = "\n\n" + reading_quality.sanitize_style(addendum)
                        full_response += block
                        yield {"data": json.dumps({"type": "content", "content": block})}
            # Topic-reading completeness: a mixed verdict must not be flattened into a
            # one-sided reading — restore a dropped support/challenge pole before 'done'.
            if (topic_bundles and not life_overview_text and not descriptive
                    and full_response and not synthesis_failed):
                pole_notes = coverage.missing_verdict_poles(
                    full_response,
                    [getattr(b, "assessment", None) for b in topic_bundles],
                )
                if pole_notes:
                    logger.info("Coverage: restoring dropped verdict pole(s): %s", pole_notes)
                    addendum = await coverage.generate_pole_addendum(
                        pole_notes, request.message
                    )
                    if addendum:
                        block = "\n\n" + reading_quality.sanitize_style(addendum)
                        full_response += block
                        yield {"data": json.dumps({"type": "content", "content": block})}
            # Anti-hallucination gate — BEFORE 'done', so a wrong placement/dasha claim is
            # corrected in the same reply instead of merely logged after delivery.
            if chart is not None and full_response and not synthesis_failed:
                contradictions = faithfulness.verify_response(full_response, chart)
                if contradictions:
                    logger.warning(
                        "Faithfulness: %d contradiction(s) for user %s — %s",
                        len(contradictions), user_id,
                        "; ".join(f"said '{c.claim}' but {c.actual}" for c in contradictions),
                    )
                    correction = faithfulness.format_corrections(contradictions)
                    if correction:
                        block = "\n\n" + reading_quality.sanitize_style(correction)
                        full_response += block
                        yield {"data": json.dumps({"type": "content", "content": block})}
            if synthesis_service.last_degraded:
                logger.warning("Reading for user %s produced by a DEGRADED fallback model",
                               user_id)
            # Per-turn quality telemetry (cheap, deterministic): leaked labels, Barnum
            # filler, missing sections, undated timing answers — regressions show up in
            # logs long before users complain.
            if full_response and not synthesis_failed and chart is not None:
                _q_issues = reading_quality.quality_issues(
                    full_response,
                    # Short follow-ups ("tell me more") legitimately skip the two-section
                    # format — don't count them as missing-header violations.
                    full_reading=bool(topic_bundles or life_overview_text)
                    and not intent_classifier.is_continuation(request.message),
                    timing_expected=timing_lead,
                )
                if _q_issues:
                    logger.warning("Reading quality issues for user %s: %s",
                                   user_id, _q_issues)
            yield {"data": json.dumps({"type": "done"})}
            completed = True
            persist = not synthesis_failed   # save only a genuine, complete reading
        except Exception:
            logger.exception("Chat pipeline failed for user %s", user_id)
            yield {"data": json.dumps({"type": "error", "error": "An error occurred. Please try again."})}
        finally:
            # Persist only a fully-streamed, genuine reading — never a partial/errored response
            # and never a canned greeting (persist stays False for both of those paths).
            if completed and persist and full_response:
                _spawn(
                    memory_service.save_turn(
                        user_id, request.session_id, request.message, full_response
                    )
                )
                # Per-turn personalization: capture volunteered facts NOW (long-term memory
                # used to depend on a /session/end call that clients may never make).
                _spawn(memory_service.capture_turn_facts(user_id, request.message))
                # Record every dated window we surfaced — the casebook the next session
                # must stay consistent with (and, once confirmed/denied, the accuracy corpus).
                for _topic, _stmt in _pending_predictions:
                    if _stmt:
                        _spawn(memory_service.save_prediction(
                            user_id, _topic, _stmt, request.message))
    return EventSourceResponse(event_generator())


@router.get("/{user_id}/sp-timing/{topic}")
async def sp_timing_debug(user_id: str, topic: str):
    """Raw Shukla-Pal scores for a topic — the inspection endpoint for testing SP mode.
    Returns every scored window with its dasha-promise reasons and EOC-scored months."""
    from dataclasses import asdict
    chart = await chart_service.get_chart(user_id)
    if chart is None:
        return {"error": "No chart found for this user."}
    if topic not in TOPIC_HOUSE_MAP:
        return {"error": f"Unknown topic '{topic}'.",
                "known_topics": sorted(TOPIC_HOUSE_MAP)}
    rules = run_rule_engine(chart)
    result = await sp_timing.build_sp_timing(
        chart, rules, topic, datetime.now(timezone.utc)
    )
    return asdict(result) if result else {"error": "No scorable windows."}


@router.post("/{user_id}/session/end")
async def end_session(user_id: str, session_id: str):
    _spawn(memory_service.summarize_session(user_id, session_id))
    return {"status": "summarization_queued", "session_id": session_id}


@router.get("/{user_id}/history/{session_id}")
async def get_history(user_id: str, session_id: str):
    return {
        "session_id": session_id,
        "turns": await memory_service.get_conversation_history(user_id, session_id),
    }
