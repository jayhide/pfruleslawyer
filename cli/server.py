#!/usr/bin/env python3
"""CLI for running the Pathfinder Rules Lawyer API server."""

import argparse
import os
import sys

from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser(
        description="Run the Pathfinder Rules Lawyer API server"
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind to (default: 127.0.0.1)"
    )
    parser.add_argument(
        "-p", "--port",
        type=int,
        default=8000,
        help="Port to bind to (default: 8000)"
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable auto-reload for development"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Number of worker processes (default: 1)"
    )
    parser.add_argument(
        "--usage",
        nargs="?",
        const=7,
        type=int,
        metavar="DAYS",
        help="Print the usage log summary for the last DAYS days (default 7) and exit"
    )

    args = parser.parse_args()
    load_dotenv()

    # The server bills friends' queries to its own key, so local testing (pfrules,
    # benchmarks, preprocessing) can keep ANTHROPIC_API_KEY. Every Anthropic client
    # in the server reads ANTHROPIC_API_KEY, and uvicorn's workers inherit os.environ.
    server_key = os.environ.get("PFRULES_SERVER_ANTHROPIC_API_KEY")
    if server_key:
        os.environ["ANTHROPIC_API_KEY"] = server_key

    if args.usage is not None:
        from pfruleslawyer.web.usage import UsageLog, format_summary

        log = UsageLog()
        print(format_summary(log.summary(days=args.usage), args.usage))
        print(f"\nLog: {log.path}")
        return

    from pfruleslawyer.web.auth import AccessConfig
    from pfruleslawyer.web.limits import ServerLimits

    try:
        limits = ServerLimits.from_env()
    except ValueError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        sys.exit(2)
    access = AccessConfig.from_env()
    if access is None:
        if args.host not in ("127.0.0.1", "localhost", "::1"):
            print(
                f"WARNING: binding to {args.host} with Cloudflare Access verification OFF "
                "(PFRULES_ACCESS_TEAM_DOMAIN / PFRULES_ACCESS_AUD unset). Anyone who can reach "
                "this port can run queries against your API key.",
                file=sys.stderr,
            )
    else:
        print(f"Cloudflare Access verification on: {access.team_domain} (aud {access.aud[:8]}...)", file=sys.stderr)
    if server_key:
        print("Anthropic key: PFRULES_SERVER_ANTHROPIC_API_KEY", file=sys.stderr)
    else:
        print(
            "Anthropic key: ANTHROPIC_API_KEY (set PFRULES_SERVER_ANTHROPIC_API_KEY to bill "
            "the server separately from local testing)",
            file=sys.stderr,
        )
    print(
        f"Models offered: {', '.join(limits.allowed_models)}; "
        f"rate limits: {limits.rate_per_minute or 'none'}/min, {limits.rate_per_hour or 'none'}/hour; "
        f"daily budget: {('$%.2f' % limits.daily_budget_usd) if limits.daily_budget_usd else 'none'}",
        file=sys.stderr,
    )

    try:
        import uvicorn
        uvicorn.run(
            "pfruleslawyer.web.app:app",
            host=args.host,
            port=args.port,
            reload=args.reload,
            workers=args.workers if not args.reload else 1,
        )
    except KeyboardInterrupt:
        print("\nServer stopped", file=sys.stderr)
        sys.exit(0)


if __name__ == "__main__":
    main()
