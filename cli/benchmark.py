#!/usr/bin/env python3
"""Ranking benchmark: run hard queries through each reranker and compare.

Cases live in config/ranking_benchmark.yaml. See that file for the schema.

Run with: poetry run pfrules-bench
"""

import argparse
import json
import sys
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv

DEFAULT_CASES = Path(__file__).parent.parent / "config" / "ranking_benchmark.yaml"
DEFAULT_RANKERS = ["none", "ms-marco", "jev"]
ALL_RANKERS = ["none", "ms-marco", "bge-large", "llm-haiku", "jev"]


def load_cases(path: Path) -> list[dict]:
    with open(path) as f:
        data = yaml.safe_load(f)
    return data.get("cases", [])


def matches(result: dict, spec: dict) -> bool:
    """Whether a search result matches a case's section spec."""
    if result.get("title", "").lower() != spec["title"].lower():
        return False
    source = spec.get("source")
    if source and source.lower() not in result.get("source_name", "").lower():
        return False
    return True


def find_rank(results: list[dict], spec: dict) -> int | None:
    """1-based rank of the first result matching spec, or None."""
    for i, result in enumerate(results, 1):
        if matches(result, spec):
            return i
    return None


def evaluate_case(results: list[dict], case: dict, top_default: int = 3) -> dict:
    """Score one ranker's results against a case.

    Returns a dict with per-section ranks and a pass flag. A case passes when
    every expected section is ranked at or above its ``top`` and every rejected
    section is absent or ranked below all expected sections.
    """
    expects = []
    for spec in case.get("expect", []):
        rank = find_rank(results, spec)
        top = spec.get("top", top_default)
        expects.append({
            "title": spec["title"], "rank": rank, "top": top,
            "ok": rank is not None and rank <= top,
        })

    worst_expected = max((e["rank"] for e in expects if e["rank"] is not None), default=None)
    rejects = []
    for spec in case.get("reject", []):
        rank = find_rank(results, spec)
        ok = rank is None or (worst_expected is not None and rank > worst_expected)
        rejects.append({"title": spec["title"], "rank": rank, "ok": ok})

    first = min((e["rank"] for e in expects if e["rank"] is not None), default=None)
    return {
        "expect": expects,
        "reject": rejects,
        "passed": all(e["ok"] for e in expects) and all(r["ok"] for r in rejects),
        "reciprocal_rank": 1.0 / first if first else 0.0,
    }


def run_benchmark(store, cases: list[dict], rankers: list[str], n_results: int, top_default: int) -> dict:
    """Run every case through every ranker. Returns {case_name: {ranker: eval}}."""
    out: dict[str, dict] = {}
    for case in cases:
        out[case["name"]] = {}
        for ranker in rankers:
            start = time.time()
            if ranker == "none":
                results = store.query(case["query"], n_results=n_results, rerank=False)
            else:
                results = store.query(
                    case["query"], n_results=n_results, rerank=True,
                    reranker_model=ranker, original_query=case["query"],
                )
            evaluation = evaluate_case(results, case, top_default)
            evaluation["seconds"] = time.time() - start
            evaluation["top_titles"] = [f"{r['title']} ({r.get('source_name', '')})" for r in results[:top_default]]
            out[case["name"]][ranker] = evaluation
    return out


def _fmt_rank(rank: int | None) -> str:
    return "-" if rank is None else str(rank)


def print_report(cases: list[dict], report: dict, rankers: list[str], verbose: bool) -> None:
    col = max(len(r) for r in rankers) + 2
    for case in cases:
        print(f"\n== {case['name']}: {case['query']}")
        if case.get("note"):
            print(f"   {case['note'].strip()}")
        header = f"   {'':44}" + "".join(f"{r:>{col}}" for r in rankers)
        print(header)
        for i, spec in enumerate(case.get("expect", [])):
            label = f"expect {spec['title'][:30]} (top {spec.get('top', '-')})"
            cells = "".join(
                f"{_fmt_rank(report[case['name']][r]['expect'][i]['rank']):>{col}}" for r in rankers
            )
            print(f"   {label:44}{cells}")
        for i, spec in enumerate(case.get("reject", [])):
            label = f"reject {spec['title'][:36]}"
            cells = "".join(
                f"{_fmt_rank(report[case['name']][r]['reject'][i]['rank']):>{col}}" for r in rankers
            )
            print(f"   {label:44}{cells}")
        status = "".join(
            f"{('PASS' if report[case['name']][r]['passed'] else 'FAIL'):>{col}}" for r in rankers
        )
        print(f"   {'result':44}{status}")
        if verbose:
            for r in rankers:
                print(f"   top for {r}: " + " | ".join(report[case["name"]][r]["top_titles"]))

    print(f"\n== Summary ({len(cases)} cases)")
    print(f"   {'ranker':12}{'passed':>8}{'MRR':>8}{'avg s':>8}")
    for r in rankers:
        evals = [report[c["name"]][r] for c in cases]
        passed = sum(e["passed"] for e in evals)
        mrr = sum(e["reciprocal_rank"] for e in evals) / len(evals) if evals else 0.0
        secs = sum(e["seconds"] for e in evals) / len(evals) if evals else 0.0
        print(f"   {r:12}{passed:>8}{mrr:>8.2f}{secs:>8.2f}")


def print_comparison(cases: list[dict], report: dict, previous: dict, rankers: list[str]) -> None:
    """Print cases whose pass status changed against a saved run."""
    prev_report = previous.get("report", {})
    changes = []
    for case in cases:
        for r in rankers:
            now = report[case["name"]][r]["passed"]
            before = prev_report.get(case["name"], {}).get(r, {}).get("passed")
            if before is not None and before != now:
                changes.append((case["name"], r, before, now))
    print("\n== Compared with saved run")
    if not changes:
        print("   no pass/fail changes")
    for name, r, before, now in changes:
        arrow = "FAIL -> PASS" if now else "PASS -> FAIL"
        print(f"   {name} [{r}]: {arrow}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ranking benchmark cases through each reranker")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="Case file (YAML)")
    parser.add_argument("--case", action="append", help="Run only this case name (repeatable)")
    parser.add_argument(
        "--rankers", nargs="+", choices=ALL_RANKERS, default=DEFAULT_RANKERS,
        help=f"Rankers to compare (default: {' '.join(DEFAULT_RANKERS)}; 'none' is retrieval only)",
    )
    parser.add_argument("-n", "--results", type=int, default=10, help="Results examined per query (default: 10)")
    parser.add_argument("--top", type=int, default=3, help="Default rank an expected section must reach (default: 3)")
    parser.add_argument("--save", type=Path, help="Write the report as JSON to this path")
    parser.add_argument("--compare", type=Path, help="Show pass/fail changes against a saved JSON report")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show each ranker's top results per case")
    args = parser.parse_args()

    load_dotenv()
    cases = load_cases(args.cases)
    if args.case:
        cases = [c for c in cases if c["name"] in set(args.case)]
        if not cases:
            print(f"No cases matched {args.case}", file=sys.stderr)
            return 1

    from pfruleslawyer.search import RulesVectorStore

    store = RulesVectorStore()
    report = run_benchmark(store, cases, args.rankers, args.results, args.top)
    print_report(cases, report, args.rankers, args.verbose)

    if args.compare:
        with open(args.compare) as f:
            print_comparison(cases, report, json.load(f), args.rankers)
    if args.save:
        with open(args.save, "w") as f:
            json.dump({"rankers": args.rankers, "results": args.results, "top": args.top, "report": report}, f, indent=2)
        print(f"\nSaved to {args.save}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
