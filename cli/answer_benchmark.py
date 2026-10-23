#!/usr/bin/env python3
"""Answer benchmark: ask the judge the community questions and grade its rulings.

Questions and their accepted answers live in config/community_questions.yaml.
Each question is answered with `answer_rules_question()` and the ruling is
graded against the accepted answer by a second model call (the grader), which
returns `correct`, `partial` or `wrong` with a one-line reason.

Run with: poetry run pfrules-answer-bench
"""

import argparse
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import redirect_stderr
from pathlib import Path

import yaml
from dotenv import load_dotenv

DEFAULT_QUESTIONS = Path(__file__).parent.parent / "config" / "community_questions.yaml"
VERDICTS = ("correct", "partial", "wrong")
VERDICT_WEIGHT = {"correct": 1.0, "partial": 0.5}

GRADER_SYSTEM = """You grade a Pathfinder 1e rules ruling against a reference answer.

The reference answer is the accepted answer (an official FAQ ruling or a strong community consensus) and is authoritative for this grading even if you would rule differently. Judge whether the ruling reaches the reference's conclusions, not whether it uses the same words or the same reasoning. Ignore citation markers like [S2].

Verdicts:
- correct: the ruling reaches the reference's main conclusion and contradicts none of its points. Different reasoning, extra caveats, and omitting a minor aside are all fine.
- partial: the ruling gets the main conclusion right but misses or contradicts a secondary point the reference makes, or it presents the right answer as one of two possibilities without committing.
- wrong: the ruling contradicts the reference's main conclusion, commits to a different answer, or says the rules do not settle a question the reference settles.

Reply with JSON only: {"verdict": "correct" | "partial" | "wrong", "reason": "<one or two sentences naming what matched or diverged>"}"""

GRADER_USER = """Question:
{question}

Reference answer:
{reference}

Ruling to grade:
{ruling}"""


def load_questions(path: Path) -> list[dict]:
    with open(path) as f:
        data = yaml.safe_load(f)
    return data.get("questions", [])


def select_questions(questions: list[dict], ids: list[str] | None = None, topics: list[str] | None = None,
                     limit: int | None = None, faq: bool | None = None) -> list[dict]:
    """Filter by id, topic and faq_backed, then truncate to `limit`."""
    out = questions
    if ids:
        wanted = set(ids)
        out = [q for q in out if q["id"] in wanted]
    if topics:
        wanted = set(topics)
        out = [q for q in out if q.get("topic") in wanted]
    if faq is not None:
        out = [q for q in out if bool(q.get("faq_backed")) == faq]
    if limit is not None:
        out = out[:limit]
    return out


def parse_verdict(text: str) -> dict:
    """Pull the grader's JSON verdict out of its reply.

    The grader is told to answer with JSON only, but a stray sentence before or
    after is tolerated: the last `{...}` holding a `verdict` wins. Anything
    unusable grades as `ungraded` so one odd reply never stops a run.
    """
    for candidate in reversed(re.findall(r"\{.*?\}", text, flags=re.DOTALL)):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        verdict = str(data.get("verdict", "")).lower().strip()
        if verdict in VERDICTS:
            return {"verdict": verdict, "reason": str(data.get("reason", "")).strip()}
    # Not valid JSON (an unescaped quote inside the reason, or a reply cut off
    # by max_tokens): take the verdict field by itself and the reason loosely.
    m = re.search(r'"verdict"\s*:\s*"(correct|partial|wrong)"', text, flags=re.IGNORECASE)
    if m:
        reason = re.search(r'"reason"\s*:\s*"(.*)', text, flags=re.DOTALL)
        reason_text = reason.group(1).strip() if reason else ""
        reason_text = re.sub(r'"\s*\}?\s*$', "", reason_text)
        return {"verdict": m.group(1).lower(), "reason": reason_text}
    return {"verdict": "ungraded", "reason": f"could not parse grader reply: {text[:500]!r}"}


def grade_ruling(question: str, reference: str, ruling: str, client, model_id: str) -> dict:
    """Ask the grader model to compare a ruling with the reference answer."""
    from pfruleslawyer.rag.rules_lawyer import total_cost

    response = client.messages.create(
        model=model_id,
        max_tokens=1024,
        system=GRADER_SYSTEM,
        messages=[{"role": "user", "content": GRADER_USER.format(
            question=question, reference=reference, ruling=ruling or "(no ruling produced)")}],
    )
    text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
    result = parse_verdict(text)
    result["grade_cost_usd"] = total_cost([response.usage], model_id)
    return result


def run_question(q: dict, store, client, model: str, grader_id: str, n_results: int, rerank: bool,
                 use_tools: bool, reranker_model: str | None, verbose: bool) -> dict:
    """Answer one question and grade the ruling. Never raises; errors become a verdict."""
    from pfruleslawyer.rag import answer_rules_question

    record = {"id": q["id"], "topic": q.get("topic"), "faq_backed": bool(q.get("faq_backed")),
              "confidence": q.get("confidence"), "question": q["question"]}
    start = time.time()
    try:
        answer = answer_rules_question(
            q["question"], n_results=n_results, model=model, verbose=verbose, rerank=rerank,
            use_tools=use_tools, reranker_model=reranker_model, store=store, client=client,
        )
        record.update(ruling=answer.text, cost_usd=answer.cost_usd, tool_calls=answer.tool_calls,
                      cited=[c["title"] for c in answer.citations])
    except Exception as e:  # noqa: BLE001 - one failed question must not end the run
        record.update(ruling="", cost_usd=None, tool_calls=0, cited=[],
                      verdict="error", reason=f"{type(e).__name__}: {e}", grade_cost_usd=None,
                      seconds=time.time() - start)
        return record
    record["seconds"] = time.time() - start
    try:
        record.update(grade_ruling(q["question"], q["answer"], answer.text, client, grader_id))
    except Exception as e:  # noqa: BLE001
        record.update(verdict="ungraded", reason=f"grader failed: {type(e).__name__}: {e}", grade_cost_usd=None)
    return record


def regrade_question(q: dict, saved: dict, client, grader_id: str) -> dict:
    """Grade a saved ruling again (new grader, grader prompt or reference answer), keeping the ruling's own numbers."""
    record = {**saved, "id": q["id"], "topic": q.get("topic"), "faq_backed": bool(q.get("faq_backed")),
              "confidence": q.get("confidence"), "question": q["question"]}
    if not saved.get("ruling"):
        record.update(verdict=saved.get("verdict", "error"), reason=saved.get("reason", "no ruling saved"))
        return record
    try:
        record.update(grade_ruling(q["question"], q["answer"], saved["ruling"], client, grader_id))
    except Exception as e:  # noqa: BLE001
        record.update(verdict="ungraded", reason=f"grader failed: {type(e).__name__}: {e}", grade_cost_usd=None)
    return record


def score(records: list[dict]) -> float | None:
    """Fraction of full marks: correct counts 1, partial 0.5, everything else 0."""
    graded = [r for r in records if r.get("verdict") in VERDICTS]
    if not graded:
        return None
    return sum(VERDICT_WEIGHT.get(r["verdict"], 0.0) for r in graded) / len(graded)


def _tally(records: list[dict]) -> str:
    c = Counter(r.get("verdict") for r in records)
    parts = [f"{c[v]} {v}" for v in VERDICTS if c[v]]
    other = sum(n for v, n in c.items() if v not in VERDICTS)
    if other:
        parts.append(f"{other} not graded")
    s = score(records)
    return f"{len(records)} question(s): {', '.join(parts) or 'none graded'}" + (f"  (score {s:.2f})" if s is not None else "")


def format_summary(records: list[dict]) -> str:
    """Totals, split by whether the accepted answer rests on a FAQ, and by topic."""
    lines = ["Summary: " + _tally(records)]
    faq = [r for r in records if r.get("faq_backed")]
    other = [r for r in records if not r.get("faq_backed")]
    if faq and other:
        lines.append("  FAQ-backed:   " + _tally(faq))
        lines.append("  rules text:   " + _tally(other))
    topics = Counter(r.get("topic") for r in records)
    if len(topics) > 1:
        for topic, _ in topics.most_common():
            lines.append(f"  {topic + ':':<13} " + _tally([r for r in records if r.get("topic") == topic]))
    seconds = sum(r.get("seconds") or 0 for r in records)
    rulings = sum(r.get("cost_usd") or 0 for r in records)
    grading = sum(r.get("grade_cost_usd") or 0 for r in records)
    lines.append(f"Time {seconds / 60:.1f} min of judge time, cost ${rulings + grading:.2f} "
                 f"(rulings ${rulings:.2f}, grading ${grading:.2f})")
    return "\n".join(lines)


def format_comparison(records: list[dict], previous: dict) -> str:
    """Verdict changes against a saved report."""
    before = previous.get("questions", {})
    lines, changed = [], 0
    for r in records:
        old = before.get(r["id"], {}).get("verdict")
        if old is None or old == r.get("verdict"):
            continue
        changed += 1
        lines.append(f"  {r['id']:<48} {old} -> {r.get('verdict')}")
    common = [r for r in records if r["id"] in before]
    old_score = score([before[r["id"]] for r in common])
    new_score = score(common)
    head = f"Compared with saved run: {changed} verdict(s) changed"
    if old_score is not None and new_score is not None:
        head += f", score {old_score:.2f} -> {new_score:.2f} on the {len(common)} common question(s)"
    return "\n".join([head] + lines)


def format_record(i: int, n: int, r: dict, verbose: bool) -> str:
    cost = f"${r['cost_usd']:.3f}" if r.get("cost_usd") is not None else "   -  "
    line = (f"[{i:>2}/{n}] {r.get('verdict', '?'):<8} {r['id']:<48} {r.get('seconds', 0):5.1f}s  {cost}"
            f"  {r.get('tool_calls', 0)} tool call(s)")
    if r.get("verdict") != "correct" or verbose:
        line += f"\n         {r.get('reason', '')}"
    return line


def main() -> int:
    parser = argparse.ArgumentParser(description="Answer the community questions and grade the rulings")
    parser.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS, help="Question file (YAML)")
    parser.add_argument("--id", action="append", help="Run only this question id (repeatable)")
    parser.add_argument("--topic", action="append", help="Run only this topic (repeatable)")
    parser.add_argument("--limit", type=int, help="Run only the first N selected questions")
    faq = parser.add_mutually_exclusive_group()
    faq.add_argument("--faq", dest="faq", action="store_true", default=None, help="Only FAQ-backed questions")
    faq.add_argument("--no-faq", dest="faq", action="store_false", help="Only questions answerable from rules text")
    parser.add_argument("--model", choices=["sonnet", "opus", "haiku"], default="sonnet", help="Judge model (default: sonnet)")
    parser.add_argument("--grader", choices=["sonnet", "opus", "haiku"], default="sonnet", help="Grader model (default: sonnet)")
    parser.add_argument("-n", "--results", type=int, default=7, help="Sections retrieved per search (default: 7)")
    parser.add_argument("--reranker", choices=["ms-marco", "bge-large", "llm-haiku", "jev"], default=None, help="Reranker model")
    parser.add_argument("--no-rerank", action="store_true", help="Disable reranking")
    parser.add_argument("--no-tools", action="store_true", help="Disable the judge's follow-up searches")
    parser.add_argument("--workers", type=int, default=1, help="Questions answered concurrently (default: 1)")
    parser.add_argument("--regrade", type=Path, metavar="REPORT",
                        help="Re-grade the rulings saved in this report instead of asking the judge again")
    parser.add_argument("--save", type=Path, help="Write the report as JSON to this path (updated after every question)")
    parser.add_argument("--compare", type=Path, help="Show verdict changes against a saved JSON report")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show the judge's searches and every grader reason")
    args = parser.parse_args()

    load_dotenv()
    questions = select_questions(load_questions(args.questions), args.id, args.topic, args.limit, args.faq)
    if not questions:
        print("No questions selected", file=sys.stderr)
        return 1

    import anthropic
    from pfruleslawyer.rag.rules_lawyer import MODEL_IDS
    from pfruleslawyer.search import RulesVectorStore

    client = anthropic.Anthropic()
    grader_id = MODEL_IDS[args.grader]
    saved = None
    if args.regrade:
        with open(args.regrade) as f:
            saved = json.load(f)
        questions = [q for q in questions if q["id"] in saved["questions"]]
        if not questions:
            print(f"No selected question has a ruling in {args.regrade}", file=sys.stderr)
            return 1
        store = None
        meta = {k: v for k, v in saved.items() if k != "questions"}
        meta.update(grader=args.grader, regraded_from=str(args.regrade))
    else:
        store = RulesVectorStore()
        meta = {"model": args.model, "grader": args.grader, "reranker": args.reranker, "rerank": not args.no_rerank,
                "tools": not args.no_tools, "results": args.results, "questions_file": str(args.questions)}

    records: dict[str, dict] = {}
    lock = threading.Lock()

    def save():
        if args.save:
            with open(args.save, "w") as f:
                json.dump({**meta, "questions": records}, f, indent=2)

    def run(q):
        if saved is not None:
            return regrade_question(q, saved["questions"][q["id"]], client, grader_id)
        return run_question(q, store, client, args.model, grader_id, args.results, not args.no_rerank,
                            not args.no_tools, args.reranker, args.verbose)

    n = len(questions)
    if saved is not None:
        print(f"Re-grading {n} saved ruling(s) from {args.regrade} with {args.grader}")
    else:
        print(f"Answering {n} question(s) with {args.model}, grading with {args.grader}"
              + (f", {args.workers} at a time" if args.workers > 1 else ""))
    quiet = open(os.devnull, "w") if not args.verbose else None
    try:
        with redirect_stderr(quiet) if quiet else _nullcontext():
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futures = {pool.submit(run, q): q for q in questions}
                for i, future in enumerate(as_completed(futures), 1):
                    r = future.result()
                    with lock:
                        records[r["id"]] = r
                        save()
                    print(format_record(i, n, r, args.verbose), flush=True)
    finally:
        if quiet:
            quiet.close()

    ordered = [records[q["id"]] for q in questions if q["id"] in records]
    print()
    print(format_summary(ordered))
    if args.compare:
        with open(args.compare) as f:
            print()
            print(format_comparison(ordered, json.load(f)))
    if args.save:
        print(f"\nSaved to {args.save}")
    return 0


class _nullcontext:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


if __name__ == "__main__":
    sys.exit(main())
