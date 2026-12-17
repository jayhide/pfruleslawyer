#!/usr/bin/env python3
"""Character-builder benchmark (pfrules-builder-bench).

Goals and the options a survey must name live in config/builder_benchmark.yaml.

Modes:
  --check    every `expect`/`avoid` title resolves to an indexed option
  recall     raw options-index recall, no LLM: the goal as one query, then
             one filtered query per option kind; reports which expected
             options each pass reached
  build      runs the builder on each goal and grades it mechanically: which
             expected options its survey cited, which avoided ones it named,
             and whether each proposed build's feats are legal in the order
             taken (prerequisite feats earlier, BAB and level minimums met)
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from dotenv import load_dotenv

from pfruleslawyer.search.options import SEARCH_DEFAULT_N, OptionsIndex, normalize_name, _strip_paren

DEFAULT_GOALS = Path(__file__).parent.parent / "config" / "builder_benchmark.yaml"

# Kinds searched one by one in the recall mode's second pass.
RECALL_KINDS = ["feat", "spell", "archetype", "class_option", "class_feature", "trait", "racial_trait", "item"]
RECALL_N_GOAL = 40
RECALL_N_KIND = SEARCH_DEFAULT_N  # what one search_options call shows the builder


def load_goals(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)["goals"]


def name_keys(title: str) -> set[str]:
    """Forms a title is matched by; "Goggles, Sniper Goggles" also answers to "Sniper Goggles"."""
    keys = {normalize_name(title), normalize_name(_strip_paren(title))}
    if "," in title:
        keys.add(normalize_name(_strip_paren(title.rsplit(",", 1)[1])))
    return keys - {""}


def matches(expected: str, titles: list[str]) -> bool:
    keys = name_keys(expected)
    return any(keys & name_keys(t) for t in titles)


def check_titles(goals: list[dict], index: OptionsIndex) -> list[str]:
    """Expected and avoided titles that are not indexed options."""
    missing = []
    for g in goals:
        for field in ("expect", "avoid"):
            for name in g.get(field) or []:
                hits = [r for r in index.find(name) if name_keys(name) & name_keys(r["title"])]
                if not hits:
                    near = ", ".join(r["title"] for r in index.find(name)[:4])
                    missing.append(f"{g['id']}: {field} {name!r} not indexed" + (f" (near: {near})" if near else ""))
    return missing


def run_recall(goal: dict, index: OptionsIndex) -> dict:
    start = time.time()
    single = [r["title"] for r in index.search(goal["goal"], n=RECALL_N_GOAL)]
    union = list(single)
    for kind in RECALL_KINDS:
        union += [r["title"] for r in index.search(goal["goal"], kind=kind, n=RECALL_N_KIND)]
    expect = goal.get("expect") or []
    avoid = goal.get("avoid") or []
    return {
        "id": goal["id"],
        "single_found": [e for e in expect if matches(e, single)],
        "union_found": [e for e in expect if matches(e, union)],
        "missed": [e for e in expect if not matches(e, union)],
        "avoid_single": [a for a in avoid if matches(a, single)],
        "expect": len(expect),
        "seconds": round(time.time() - start, 2),
    }


def format_recall(records: list[dict]) -> str:
    lines = []
    tot = sum(r["expect"] for r in records)
    s = sum(len(r["single_found"]) for r in records)
    u = sum(len(r["union_found"]) for r in records)
    for r in records:
        lines.append(f"{r['id']:22} goal-only {len(r['single_found'])}/{r['expect']}  "
                     f"per-kind {len(r['union_found'])}/{r['expect']}"
                     + (f"  missed: {', '.join(r['missed'])}" if r["missed"] else "")
                     + (f"  AVOID hit: {', '.join(r['avoid_single'])}" if r["avoid_single"] else ""))
    lines.append("")
    lines.append(f"Recall, goal as one query (top {RECALL_N_GOAL}): {s}/{tot} = {s / tot:.2f}")
    lines.append(f"Recall, plus one query per kind (top {RECALL_N_KIND} each): {u}/{tot} = {u / tot:.2f}")
    return "\n".join(lines)


def grade_build_answer(goal: dict, answer, index: OptionsIndex) -> dict:
    """Mechanical grade of a builder answer: survey recall, avoided names, build legality."""
    from pfruleslawyer.rag.builder import check_build_legality

    cited_titles = [c["title"] for c in answer.citations]
    expect = goal.get("expect") or []
    avoid = goal.get("avoid") or []
    named = answer.text.lower()
    legality = [check_build_legality(b, index) for b in answer.builds]
    return {
        "id": goal["id"],
        "found": [e for e in expect if matches(e, cited_titles)],
        "missed": [e for e in expect if not matches(e, cited_titles)],
        "avoid_cited": [a for a in avoid if matches(a, cited_titles)],
        "avoid_named": [a for a in avoid if a.lower() in named],
        "expect": len(expect),
        "builds": len(answer.builds),
        "legality": legality,
        "illegal_feats": sum(len(l["problems"]) for l in legality),
        "cost_usd": answer.cost_usd,
        "tool_calls": answer.tool_calls,
        "tokens": answer.tokens,
    }


def format_build(records: list[dict]) -> str:
    lines = []
    tot = sum(r["expect"] for r in records)
    found = sum(len(r["found"]) for r in records)
    for r in records:
        line = (f"{r['id']:22} survey {len(r['found'])}/{r['expect']}  builds {r['builds']}  "
                f"illegal {r['illegal_feats']}  {r['tool_calls']} tools  ${(r['cost_usd'] or 0):.3f}  {r['seconds']:.0f}s")
        if r["missed"]:
            line += f"  missed: {', '.join(r['missed'])}"
        if r["avoid_cited"]:
            line += f"  AVOID cited: {', '.join(r['avoid_cited'])}"
        lines.append(line)
        for lg in r["legality"]:
            for p in lg["problems"]:
                lines.append(f"    {lg['name']}: {p}")
    cost = sum(r["cost_usd"] or 0 for r in records)
    lines.append("")
    lines.append(f"Survey recall: {found}/{tot} = {found / tot:.2f}" if tot else "Survey recall: n/a")
    lines.append(f"Builds proposed: {sum(r['builds'] for r in records)}, illegal feat placements: "
                 f"{sum(r['illegal_feats'] for r in records)}")
    lines.append(f"Cost ${cost:.2f}, mean {sum(r['seconds'] for r in records) / max(len(records), 1):.0f}s per goal")
    return "\n".join(lines)


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Character-builder benchmark")
    parser.add_argument("--goals", type=Path, default=DEFAULT_GOALS, help="Goal file (YAML)")
    parser.add_argument("--mode", choices=["recall", "build"], default="recall")
    parser.add_argument("--check", action="store_true", help="Only check that every expected title is indexed")
    parser.add_argument("--id", action="append", help="Run only this goal id (repeatable)")
    parser.add_argument("--limit", type=int, help="Run only the first N goals")
    parser.add_argument("--model", choices=["sonnet", "opus", "haiku"], default="sonnet", help="Builder model (build mode)")
    parser.add_argument("--workers", type=int, default=1, help="Goals built concurrently (build mode)")
    parser.add_argument("--regrade", type=Path, metavar="REPORT",
                        help="Build mode: re-run the legality check on the builds saved in a report, no model calls")
    parser.add_argument("--save", type=Path, help="Write the report as JSON to this path")
    parser.add_argument("-v", "--verbose", action="store_true", help="Print each builder answer (build mode)")
    args = parser.parse_args()

    goals = load_goals(args.goals)
    if args.id:
        goals = [g for g in goals if g["id"] in args.id]
    if args.limit:
        goals = goals[:args.limit]
    index = OptionsIndex()

    if args.check:
        missing = check_titles(goals, index)
        print("\n".join(missing) if missing else f"All titles of {len(goals)} goals are indexed.")
        return 1 if missing else 0

    if args.regrade:
        from pfruleslawyer.rag.builder import check_build_legality

        saved = json.loads(args.regrade.read_text())
        records = [r for r in saved["records"] if not args.id or r["id"] in args.id]
        for r in records:
            r["legality"] = [check_build_legality(b, index) for b in r.get("builds_json") or []]
            r["illegal_feats"] = sum(len(l["problems"]) for l in r["legality"])
        print(format_build(records))
        if args.save:
            args.save.write_text(json.dumps({**saved, "records": records}, indent=1))
        return 0

    records = []
    if args.mode == "recall":
        for g in goals:
            records.append(run_recall(g, index))
        print(format_recall(records))
    else:
        from pfruleslawyer.rag.builder import build_character
        from pfruleslawyer.search import RulesVectorStore

        store = RulesVectorStore()
        store.warmup()
        index = OptionsIndex(store=store)
        index.warmup()
        lock = threading.Lock()

        def run(g):
            start = time.time()
            try:
                answer = build_character(g["goal"], model=args.model, store=store, options=index,
                                         level=g.get("level"))
            except Exception as e:  # one failed goal should not lose the run
                print(f"{g['id']}: error {e}", file=sys.stderr)
                return
            rec = grade_build_answer(g, answer, index)
            rec["seconds"] = round(time.time() - start, 1)
            rec["answer"] = answer.text
            rec["builds_json"] = answer.builds
            rec["sources"] = [s["title"] for s in answer.sources]
            with lock:
                records.append(rec)
                print(f"[{len(records)}/{len(goals)}] {g['id']}: survey {len(rec['found'])}/{rec['expect']}, "
                      f"{rec['builds']} build(s), ${(rec['cost_usd'] or 0):.3f}", file=sys.stderr)
                if args.verbose:
                    print(answer.text + "\n")
                if args.save:
                    args.save.parent.mkdir(parents=True, exist_ok=True)
                    args.save.write_text(json.dumps({"mode": args.mode, "model": args.model, "records": records}, indent=1))

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            list(pool.map(run, goals))
        order = {g["id"]: i for i, g in enumerate(goals)}
        records.sort(key=lambda r: order[r["id"]])
        print(format_build(records))

    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(json.dumps({"mode": args.mode, "model": args.model, "records": records}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
