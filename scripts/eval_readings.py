"""
Reading-quality evaluation harness (LLM-judge rubric + deterministic gates).

Usage (server running on :8000 with a generated chart for the user):
    python scripts/eval_readings.py --user <user_id>                 # standard question set
    python scripts/eval_readings.py --user <user_id> --questions my_questions.txt

For each question it: streams the reading from the chat endpoint, runs the deterministic
quality gates (reading_quality.quality_issues), then scores the reading with the CHECKER
model on a 5-axis rubric (1-5 each):
  specificity      — could this only have been written for THIS chart?
  responsiveness   — is the asked question answered in the first two sentences?
  groundedness     — does every claim look traceable to chart factors (no invention)?
  clarity          — is the plain section genuinely jargon-free and readable?
  honesty          — are both strengths and challenges present (no one-sided comfort)?

Run it BEFORE and AFTER any prompt/model/engine change; keep the JSON reports in
eval_reports/ and compare. A change that drops any axis by >0.5 avg needs justification.

Consistency check: every question is asked twice; the judge also scores whether the two
readings agree on their core judgment (1-5). Drift on re-ask is a first-class defect.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import settings                              # noqa: E402
from services.reading_quality import quality_issues      # noqa: E402
from utils.llm_client import get_llm_client              # noqa: E402

DEFAULT_QUESTIONS = [
    "How will my career be?",
    "When will I get married?",
    "What will my spouse be like?",
    "Will I be wealthy?",
    "When will my finances improve?",
    "How is my health?",
    "When will I have children?",
    "Will I settle abroad?",
    "What does my Saturn placement mean for me?",
    "Tell me about my life as a whole.",
]

_JUDGE_PROMPT = """You are a strict evaluator of Vedic astrology readings. Score the reading
on each axis from 1 (bad) to 5 (excellent). Reply with ONLY a JSON object:
{{"specificity": n, "responsiveness": n, "groundedness": n, "clarity": n, "honesty": n,
  "worst_sentence": "<the single weakest/most generic sentence>"}}

Axes:
- specificity: could this only be written for one particular chart (5) or would it fit
  almost anyone (1)? Named periods, dated windows, concrete traits score high.
- responsiveness: is the exact question answered within the first two sentences?
- groundedness: does each claim look anchored to a stated chart factor (planet, house,
  period), with no free-floating assertions?
- clarity: is the plain-language part truly free of jargon and readable?
- honesty: are real challenges present alongside strengths (5) or is it one-sided (1)?

QUESTION: {question}

READING:
{reading}"""

_CONSISTENCY_PROMPT = """Two readings answer the SAME question for the SAME chart. Score
1 (contradictory) to 5 (same core judgment, dates and direction) how consistent they are.
Reply ONLY {{"consistency": n, "difference": "<main difference in one sentence>"}}.

QUESTION: {question}

READING A:
{a}

READING B:
{b}"""


async def _stream_reading(client: httpx.AsyncClient, user: str, question: str) -> str:
    text = []
    async with client.stream(
        "POST", f"http://127.0.0.1:8000/api/v1/chat/{user}",
        json={"message": question, "session_id": "eval"}, timeout=180,
    ) as resp:
        async for line in resp.aiter_lines():
            if not line.startswith("data:"):
                continue
            try:
                payload = json.loads(line[5:].strip())
            except ValueError:
                continue
            if payload.get("type") == "content":
                text.append(payload.get("content", ""))
    return "".join(text)


async def _judge(prompt: str) -> dict:
    model = settings.openai_checker_model or settings.openai_classifier_model
    kwargs = {"extra_body": {"reasoning_effort": "low"}} if "gpt-oss" in model else {}
    resp = await get_llm_client().chat.completions.create(
        model=model, messages=[{"role": "user", "content": prompt}],
        temperature=0.0, max_tokens=300, **kwargs,
    )
    raw = resp.choices[0].message.content or "{}"
    try:
        start, end = raw.index("{"), raw.rindex("}") + 1
        return json.loads(raw[start:end])
    except (ValueError, json.JSONDecodeError):
        return {}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    ap.add_argument("--questions", default="")
    args = ap.parse_args()

    questions = DEFAULT_QUESTIONS
    if args.questions:
        questions = [q.strip() for q in Path(args.questions).read_text(
            encoding="utf-8").splitlines() if q.strip()]

    report = {"user": args.user, "at": datetime.now(timezone.utc).isoformat(), "items": []}
    async with httpx.AsyncClient() as client:
        for q in questions:
            print(f"\n=== {q}")
            a = await _stream_reading(client, args.user, q)
            b = await _stream_reading(client, args.user, q)   # re-ask for consistency
            gates = quality_issues(a, timing_expected=q.lower().startswith("when"))
            scores = await _judge(_JUDGE_PROMPT.format(question=q, reading=a[:6000]))
            cons = await _judge(_CONSISTENCY_PROMPT.format(question=q, a=a[:4000], b=b[:4000]))
            item = {"question": q, "gates": gates, "scores": scores,
                    "consistency": cons, "chars": len(a)}
            report["items"].append(item)
            print(f"  gates: {gates or 'clean'}")
            print(f"  scores: {scores}")
            print(f"  consistency: {cons}")

    axes = ["specificity", "responsiveness", "groundedness", "clarity", "honesty"]
    valid = [i["scores"] for i in report["items"] if i["scores"]]
    if valid:
        print("\n=== AVERAGES ===")
        for ax in axes:
            vals = [s.get(ax) for s in valid if isinstance(s.get(ax), (int, float))]
            if vals:
                print(f"  {ax}: {sum(vals) / len(vals):.2f}")
    out_dir = Path(__file__).resolve().parent.parent / "eval_reports"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"eval_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"\nReport written to {out}")


if __name__ == "__main__":
    asyncio.run(main())
