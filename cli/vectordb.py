#!/usr/bin/env python3
"""CLI for managing the rules vector store."""

import argparse

from dotenv import load_dotenv

from pfruleslawyer.search import RulesVectorStore, DEFAULT_RERANKER
from pfruleslawyer.search.options import OptionsIndex, format_row
from pfruleslawyer.search.vector_store import build_index


def main():
    """Build index and run queries."""
    load_dotenv()  # TYPESAFE_API_KEY for the jev reranker
    parser = argparse.ArgumentParser(description="Build and query the rules vector store")
    parser.add_argument("--build", action="store_true", help="Build/rebuild the index")
    parser.add_argument(
        "--rebuild-indices", action="store_true",
        help="Rebuild only the lemmatized keyword/title indices (no re-embedding)"
    )
    parser.add_argument(
        "--build-options", action="store_true",
        help="Rebuild only the character options index (the builder's search by effect text); --build also does this"
    )
    parser.add_argument(
        "--rebuild-option-records", action="store_true",
        help="Rewrite options.json (row summaries, prerequisites, feat graph) from the sections without re-embedding"
    )
    parser.add_argument(
        "--options", type=str, metavar="QUERY",
        help="Search the character options index by what an option does"
    )
    parser.add_argument("--kind", type=str, help="With --options: feat, spell, archetype, trait, item, class_option...")
    parser.add_argument("--class", dest="classes", action="append", help="With --options: options this class can take (repeatable)")
    parser.add_argument("--max-level", type=int, help="With --options: available by this character level")
    parser.add_argument("--query", "-q", type=str, help="Query to search for")
    parser.add_argument("--results", "-n", type=int, default=5, help="Number of results")
    parser.add_argument("--no-rerank", action="store_true", help="Disable cross-encoder reranking")
    parser.add_argument(
        "--reranker",
        choices=["ms-marco", "bge-large", "llm-haiku", "jev"],
        default=None,
        help=f"Reranker model (default: {DEFAULT_RERANKER})"
    )

    args = parser.parse_args()

    if args.build:
        store = build_index()
        print("\nBuilding character options index...")
        print(f"Options: {OptionsIndex(store=store).build()}")
        print()
    elif args.build_options:
        print("Building character options index...")
        print(f"Options: {OptionsIndex().build()}\n")
    elif args.rebuild_option_records:
        print("Rewriting options.json (summaries, prerequisites, feat graph) without re-embedding...")
        try:
            print(f"Options: {OptionsIndex().rebuild_records()}\n")
        except RuntimeError as e:
            raise SystemExit(f"options.json not rewritten: {e}")
    elif args.rebuild_indices:
        store = RulesVectorStore()
        print("Rebuilding lemmatized indices...")
        store.rebuild_lemmatized_indices()
        print(f"Saved lemmatized indices to {store._lemmatized_indices_path}\n")

    if args.query:
        store = RulesVectorStore()
        rerank = not args.no_rerank
        results = store.query(args.query, n_results=args.results, rerank=rerank, reranker_model=args.reranker)

        print(f"Query: {args.query}")
        print(f"Found {len(results)} results (rerank={'on' if rerank else 'off'}):\n")

        for i, result in enumerate(results, 1):
            print(f"{i}. [{result['source_file']}] {result['title']}")

            # Show combined/rerank score if available, otherwise retrieval score
            if 'combined_score' in result:
                print(f"   Combined score: {result['combined_score']:.3f} (rerank: {result['rerank_score']:.2f}, retrieval: {result['score']:.3f})")
            else:
                print(f"   Score: {result['score']:.3f}")

            # Build retrieval score breakdown
            components = [f"semantic: {result.get('semantic_score', 0):.3f}"]
            if result.get('keyword_boost', 0) > 0:
                components.append(f"keyword: +{result['keyword_boost']:.2f}")
            if result.get('subheading_boost', 0) > 0:
                components.append(f"subheading: +{result['subheading_boost']:.2f}")
            if result.get('title_boost', 0) > 0:
                components.append(f"title: +{result['title_boost']:.2f}")
            print(f"   Retrieval breakdown: {', '.join(components)}")

            print(f"   {result['description']}")
            print()

    if args.options:
        index = OptionsIndex()
        results = index.search(args.options, kind=args.kind, classes=args.classes,
                               max_level=args.max_level, n=args.results)
        print(f"Options for: {args.options}\n")
        for i, rec in enumerate(results, 1):
            print(format_row(rec, i) + f"\n   distance {rec['distance']:.3f}  {rec['url']}")

    if not (args.build or args.build_options or args.rebuild_option_records or args.rebuild_indices or args.query or args.options):
        # Default: show stats or build if needed
        store = RulesVectorStore()
        stats = store.get_stats()

        if stats["document_count"] == 0:
            print("No index found. Building index...")
            build_index()
        else:
            print("Vector store stats:")
            for key, value in stats.items():
                print(f"  {key}: {value}")

            print("\nExample queries:")
            print('  poetry run python -m cli.vectordb -q "how does grappling work"')
            print('  poetry run python -m cli.vectordb -q "attack of opportunity"')
            print('  poetry run python -m cli.vectordb -q "what happens when I fall unconscious"')


if __name__ == "__main__":
    main()
