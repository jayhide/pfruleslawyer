#!/usr/bin/env python3
"""CLI for asking Pathfinder 1e rules questions using RAG."""

import argparse
import sys

from pfruleslawyer.rag import answer_rules_question, format_citations, interactive_mode, Colors
from pfruleslawyer.rag.builder import build_character, builder_interactive, format_build_answer
from pfruleslawyer.rag.cite import cite_interactive, cite_rules, format_cite
from pfruleslawyer.rag.lookup import format_lookup, lookup_interactive, lookup_rules
from pfruleslawyer.search import DEFAULT_RERANKER


def main():
    parser = argparse.ArgumentParser(
        description="Ask questions about Pathfinder 1e rules using RAG"
    )
    parser.add_argument(
        "question",
        nargs="?",
        help="The rules question to ask (omit for interactive mode)"
    )
    parser.add_argument(
        "-n", "--results",
        type=int,
        default=3,
        help="Number of relevant sections to retrieve (default: 3)"
    )
    parser.add_argument(
        "--model",
        choices=["sonnet", "opus", "haiku"],
        default="sonnet",
        help="Claude model to use: sonnet, opus or haiku (default: sonnet)"
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Print debug information"
    )
    parser.add_argument(
        "--no-rerank",
        action="store_true",
        help="Disable cross-encoder reranking"
    )
    parser.add_argument(
        "--reranker",
        choices=["ms-marco", "bge-large", "llm-haiku", "jev"],
        default=None,
        help=f"Reranker model (default: {DEFAULT_RERANKER})"
    )
    parser.add_argument(
        "--no-tools",
        action="store_true",
        help="Disable model-initiated searches (use only initial context)"
    )
    parser.add_argument(
        "--timing",
        action="store_true",
        help="Show timing breakdown for each operation"
    )
    parser.add_argument(
        "--lookup",
        action="store_true",
        help="Return the matching rules sections with snippets instead of a ruling (no LLM)"
    )
    parser.add_argument(
        "--cite",
        action="store_true",
        help="Run the judge's research (with follow-up searches) but return verified verbatim quotations instead of a ruling"
    )
    parser.add_argument(
        "--build",
        action="store_true",
        help="Character builder: survey the options for a goal (e.g. \"a PC who specializes in sniping\") and propose builds"
    )
    parser.add_argument(
        "--level",
        type=int,
        help="With --build: the level the builds should reach (default 12, or what the goal says)"
    )
    parser.add_argument(
        "--extract",
        action="store_true",
        help="With --lookup: have Claude Haiku pick verbatim quotes for the top results (one small model call)"
    )

    args = parser.parse_args()

    try:
        if args.build:
            if args.question:
                answer = build_character(args.question, model=args.model, verbose=args.verbose,
                                         timing=args.timing, level=args.level)
                from pfruleslawyer.search.options import OptionsIndex
                print(format_build_answer(answer, OptionsIndex()), end="")
            else:
                builder_interactive(model=args.model, verbose=args.verbose, timing=args.timing)
        elif args.cite:
            if args.question:
                result = cite_rules(
                    args.question,
                    n_results=args.results,
                    model=args.model,
                    verbose=args.verbose,
                    rerank=not args.no_rerank,
                    use_tools=not args.no_tools,
                    reranker_model=args.reranker,
                    timing=args.timing,
                )
                print(format_cite(result, color=sys.stdout.isatty()), end="")
            else:
                cite_interactive(
                    n_results=args.results,
                    model=args.model,
                    rerank=not args.no_rerank,
                    use_tools=not args.no_tools,
                    verbose=args.verbose,
                    reranker_model=args.reranker,
                    timing=args.timing,
                )
        elif args.lookup:
            if args.question:
                records = lookup_rules(
                    args.question,
                    n_results=args.results,
                    rerank=not args.no_rerank,
                    reranker_model=args.reranker,
                    extractive=args.extract,
                    verbose=args.verbose or args.timing,
                )
                print(format_lookup(records, color=sys.stdout.isatty()), end="")
            else:
                lookup_interactive(
                    n_results=args.results,
                    rerank=not args.no_rerank,
                    reranker_model=args.reranker,
                    extractive=args.extract,
                    verbose=args.verbose or args.timing,
                )
        elif args.question:
            # Single question mode
            answer = answer_rules_question(
                args.question,
                n_results=args.results,
                model=args.model,
                verbose=args.verbose,
                rerank=not args.no_rerank,
                use_tools=not args.no_tools,
                reranker_model=args.reranker,
                timing=args.timing
            )
            print(answer.text)
            if answer.citations:
                print()
                print(format_citations(answer.citations), end="")
        else:
            # Interactive mode
            interactive_mode(
                n_results=args.results,
                model=args.model,
                rerank=not args.no_rerank,
                use_tools=not args.no_tools,
                verbose=args.verbose,
                reranker_model=args.reranker,
                timing=args.timing
            )
    except KeyboardInterrupt:
        print(f"\n{Colors.DIM}Interrupted{Colors.RESET}", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
