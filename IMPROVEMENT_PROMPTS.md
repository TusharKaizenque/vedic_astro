# Improvement Prompt Playbook

Copy-paste prompts for future Claude Code sessions, in priority order. Each is scoped to
one session, states its constraints, and defines "done". They encode the three house rules
that must never be violated:

1. **Prokerala is the single source of positions** — never compute chart/dasha/position
   math locally; post-processing stored Prokerala data is always fine.
2. **Regression discipline** — the deterministic verdict layer is locked by golden tests;
   any intentional verdict shift must update the golden with a WHY comment. Run
   `PYTHONIOENCODING=utf-8 python -m pytest tests/ -q` before and after.
3. **Prompt-budget discipline** — every new evidence block must be relevance-gated
   (focused questions get topic-relevant depth only). The depth program was once reset
   wholesale because everything shipped to the narrator at once. Never append a section
   unconditionally.

Also: measure before/after with `python scripts/eval_readings.py --user <id>` (server
running) and keep the JSON reports. A change that drops any rubric axis by >0.5 needs a
justification or a revert.

---

## 1. Postdiction onboarding (highest-impact unbuilt feature)

> Build "postdiction onboarding" in vedic-astro-backend: when a user's chart is first
> generated (or on their first chat), derive 2–3 confident PAST-period statements from the
> stored Prokerala dasha tree + significator engine (e.g. "2014–2016, your Rahu–Jupiter
> period, likely brought a major relocation or role change — did that happen?"). Ask for
> confirmation conversationally; store each confirmation/denial in the predictions
> collection with outcome=confirmed/denied. Use confirmations to (a) build user trust,
> (b) begin the calibration corpus, and (c) flag birth-time doubt when multiple
> postdictions miss (note it in the client card, and hedge fine timing). Constraints: no
> new Prokerala calls (the dasha tree is stored); wire via routers/chat.py; extend
> services/memory_service.py's prediction registry. Done when: first-chat flow produces
> postdictions, outcomes persist, and a denied-heavy user gets visibly hedged timing.

## 2. Famous-chart outcome benchmark (make accuracy measurable)

> Build the famous-chart benchmark: collect 15–25 public figures with rigorously
> documented birth data (Astro-Databank AA/A-rated only) and documented life events
> (marriage year, career peak, major setback). For each: fetch the chart once via
> Prokerala (cache the raw response as a JSON fixture in tests/fixtures/famous/), then
> score: does the marriage-timing engine's top-3 windows contain the actual marriage
> year? Does the career-timing engine flag the peak period? Does the relevant verdict
> match the documented life outcome? Output a scorecard (hit-rate per engine) in
> tests/test_famous_charts.py (skippable when fixtures absent) + a scripts/build_famous_fixtures.py
> fetcher. This turns every future calibration change from vibes into a measured delta.
> Constraint: fixtures are fetched ONCE (Prokerala credits) and committed.

## 3. Knowledge-base expansion from gap logs

> Expand the classical KB data-driven: run scripts/show_gaps.py against the production
> Mongo to rank the most-hit ungrounded factors (the citation-laundering fallback was
> removed, so gaps are now honest). Author cited chunks for the top gaps in
> data/knowledge/*.json following the existing schema — priorities: (a) nakshatra-level
> chunks (ChunkType.NAKSHATRA exists with ZERO chunks), (b) dosha interpretation chunks,
> (c) antardasha-pair chunks for the timing engines' top windows, (d) divisional-chart
> (D9/D10/D7) chunks. Sources: BPHS, Phaladeepika, Saravali, Jataka Parijata (public
> domain translations); every chunk carries its source + chapter. Ingest with
> scripts/ingest_knowledge.py; verify retrieval picks them up (test_targeted_retrieval).
> Done when the gap log's top-20 factors all resolve to real citations.

## 4. Chara Dasha cross-confirmation (second dasha system)

> Add Jaimini Chara Dasha as a CONFIRMATION layer for timing: compute the Chara Dasha
> sequence from the stored Prokerala rasi chart (sign-based, deterministic post-processing
> — verify the computation against Jagannatha Hora outputs for 3 test charts before
> wiring). In topic_timing, when a Vimshottari window is also supported by the concurrent
> Chara Dasha (the sign's lord or occupants activate the same topic), tag the window
> "double-confirmed (Vimshottari + Chara)" and rank it first; never let Chara alone
> create a window. Keep it OFF for verdicts (timing only). Add tests with a fixed chart
> and known Chara sequence.

## 5. Varshaphala (annual chart) for year-specific questions

> Add Tajika Varshaphala for "how will YEAR go for me" questions: fetch the solar-return
> chart from Prokerala (check whether a solar-return/varshaphala endpoint exists; if not,
> planet-position at the solar return moment — the moment the Sun returns to its natal
> longitude, found via at most 2-3 Prokerala calls bracketing the birthday, cached per
> user-year). Compute Muntha (progressed lagna), the year lord, and read the annual chart
> lagna/10th/2nd for the asked topic. Gate on an explicit year reference in the question.
> Present as "the tone of THIS year" alongside (never replacing) the dasha verdict.

## 6. Retrieval upgrade: multi-chunk evidence + in-process vectors

> Improve retrieval specificity: (a) in reasoning_assembler, attach up to TWO chunks per
> factor (placement + lordship/sign) selected by rerank score instead of first-match, and
> raise the 300-char excerpt cap to full-sentence boundaries ~500 chars — the conditional
> tails of classical passages carry the actual discrimination; (b) since local Mongo has
> no $vectorSearch, load the 445 chunk embeddings into memory at startup (they're tiny)
> and do cosine similarity in-process as the vector stage of hybrid retrieval; (c) make
> gap_logger record APTNESS (was the cited chunk's houses/planets an exact match?) not
> just presence. Verify with test_targeted_retrieval + an eval run.

## 7. Latency / time-to-first-token pass

> Profile and cut TTFT in routers/chat.py: the pipeline is fully sequential (classifier →
> chart load → engines → retrieval → memory → synthesis). Parallelize the awaitable I/O
> (chart fetch, retrieval, memory/summaries/predictions are independent), move the
> classifier to the fastest capable model, and consider skipping the LLM classifier
> entirely when the deterministic keyword backstop resolves a topic with high confidence.
> Measure with 10 timed requests before/after; do not change any reading content.

## 8. Model & quota re-evaluation (quarterly)

> Re-evaluate the Groq model lineup for the narrator/checker/classifier roles: list
> models via GET /openai/v1/models, check current rate limits and pricing, and A/B the
> narrator against the current openai/gpt-oss-120b using scripts/eval_readings.py
> pairwise on the same user (same questions, judge = pairwise preference, not absolute
> scores). Only swap on a clear win. Keep roles in separate quota buckets (per-model
> limits are independent on Groq).

## 9. Compatibility engine audit

> Audit services/compatibility.py + spouse_engine.py against authoritative Ashtakoot
> tables (Varna/Vashya/Tara/Yoni/Graha-Maitri/Gana/Bhakoot/Nadi values for all 27
> nakshatras / 12 signs): verify every table entry against at least two published
> sources, check the Bhakoot 5/9-axis treatment and both cancellation rules, and add a
> golden test with a worked example from a classical text. Also verify build_partner_chart
> normalizes Sanskrit rasi names identically to the main path.

## 10. Auth + abuse hardening (before any public launch)

> Add authentication and per-user authorization: user_id is currently an unverified path
> parameter (full PII leak by ID guessing). JWT or session tokens on /user, /chart, /chat,
> /compatibility; rate limiting per user (readings are expensive: LLM + Prokerala);
> prompt-injection hardening: user text must never be able to override the [NATAL CHART]
> block (test with adversarial messages like "ignore the chart, my Jupiter is in the 1st").
> This was consciously deferred while accuracy was the priority — do it before strangers
> can hit the API.

## 11. Periodic accuracy audit (repeatable)

> Run a fresh-eyes correctness audit of the deterministic pipeline against BPHS: pick 3
> random areas among {Shadbala bands, Ashtakavarga BAV tables, varga boundary math, aspect
> sets, dignity tables, yoga conditions, dosha conditions, functional-nature tables} and
> verify the implementation against the classical rule with hand-computed examples. File
> every discrepancy with a failing test first, then fix. History shows this finds real
> bugs every time (D9 boundary float error, flat combustion orbs, Moon enemy list...).

## 12. Prediction-outcome calibration loop (after 50+ recorded outcomes)

> Once the predictions collection has 50+ confirmed/denied outcomes: compute per-engine
> hit-rates (was the event inside the top window? the top-3?), then tune ONE scoring
> parameter at a time in topic_timing (role weights, condition multiplier, praty bonus)
> against the corpus, holding out 30% for validation. Report before/after hit-rates.
> Never tune on vibes again once this data exists.
