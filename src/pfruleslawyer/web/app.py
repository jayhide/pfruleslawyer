"""FastAPI application for the Pathfinder Rules Lawyer API."""

import asyncio
import json
import logging
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from pfruleslawyer.rag import Conversation, answer_rules_question
from pfruleslawyer.rag.builder import build_character, check_build_legality
from pfruleslawyer.rag.cite import cite_rules
from pfruleslawyer.rag.lookup import lookup_rules
from pfruleslawyer.search import RulesVectorStore
from pfruleslawyer.search import snippets
from pfruleslawyer.web import auth
from pfruleslawyer.web import limits as limits_module
from pfruleslawyer.web.auth import AccessConfig, AccessVerifier, user_of
from pfruleslawyer.web.limits import Guardrails, ServerLimits
from pfruleslawyer.web.models import (
    AskRequest,
    AskResponse,
    BuildRequest,
    BuildResponse,
    CiteRequest,
    CiteResponse,
    ConversationState,
    HealthResponse,
    LookupRequest,
    LookupResponse,
    MeResponse,
    StatsResponse,
)
from pfruleslawyer.web.streaming import get_options, get_store, stream_rules_question
from pfruleslawyer.web.usage import UsageLog, UsageRecord

logger = logging.getLogger(__name__)

# Static files directory (built frontend)
STATIC_DIR = Path(__file__).parent.parent.parent.parent / "data" / "static"

# Global store reference for stats endpoint
_store: RulesVectorStore | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager for startup/shutdown."""
    global _store
    # Build and warm the shared vector store (indices, lemmatizer, embedding
    # model) so no request pays first-query latency. Streaming requests use
    # the same instance via get_store().
    _store = get_store()
    # Lookup mode scores passages with the local cross-encoder; loading it
    # takes about 2s, so do it now rather than on the first lookup. The
    # model is optional: without it snippets fall back to retrieval passages.
    try:
        snippets.warmup()
    except Exception as e:  # pragma: no cover - depends on the local install
        logger.warning("Snippet cross-encoder unavailable: %s", e)
    # Builder mode's options index and its bge-large embedder (torch plus
    # about 1.3GB) take several seconds to load; load them now so the first
    # Build request does not wait. PFRULES_PRELOAD_OPTIONS=0 defers the load
    # to that first request instead, for a box short on memory. A failure
    # (no options.json yet) leaves builds to fail with the error, not startup.
    if os.environ.get("PFRULES_PRELOAD_OPTIONS", "1") != "0":
        started = time.perf_counter()
        try:
            get_options()
            # uvicorn's log config hides this module's INFO records; the other
            # startup lines (cli/server.py) go to stderr too
            print(f"Options index (builder) loaded in {time.perf_counter() - started:.1f}s", file=sys.stderr)
        except Exception as e:  # pragma: no cover - depends on the local index
            logger.warning("Options index unavailable, builder requests will fail: %s", e)
    yield
    # Cleanup on shutdown
    _store = None


def create_app(
    limits: ServerLimits | None = None,
    verifier: AccessVerifier | None = None,
    usage_log: UsageLog | None = None,
    access: AccessConfig | None = None,
) -> FastAPI:
    """Build the application.

    Defaults come from the environment (see `limits.py` and `auth.py`); tests
    pass their own limits, verifier and usage log.
    """
    limits = limits or ServerLimits.from_env()
    if verifier is None:
        access = access or AccessConfig.from_env()
        if access is not None:
            verifier = AccessVerifier(access)
    usage_log = usage_log or UsageLog()

    app = FastAPI(
        title="Pathfinder Rules Lawyer API",
        description="RAG-powered Pathfinder 1e rules assistant",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.guardrails = Guardrails(limits)
    app.state.usage_log = usage_log
    app.state.auth_enabled = verifier is not None
    app.state.judge_slots = None  # asyncio.Semaphore, created on the serving loop
    # Middleware runs outermost-last-added: the request checks (body size,
    # JSON content type, cross-site refusal) sit inside authentication, so an
    # unauthenticated request is a 401 whatever else is wrong with it.
    limits_module.install(app, limits)
    auth.install(app, verifier)
    register_routes(app)
    return app


def guardrails_of(request: Request) -> Guardrails:
    return request.app.state.guardrails


def usage_log_of(request: Request) -> UsageLog:
    return request.app.state.usage_log


def judge_slots(request: Request) -> asyncio.Semaphore:
    """The semaphore bounding simultaneous judge runs, created on first use."""
    state = request.app.state
    if state.judge_slots is None:
        state.judge_slots = asyncio.Semaphore(state.guardrails.limits.max_concurrent_judge)
    return state.judge_slots


def to_conversation(state: ConversationState | None) -> Conversation | None:
    """The RAG module's conversation record for a request's conversation state."""
    if state is None:
        return None
    return Conversation(
        messages=state.messages,
        sources=[s.model_dump() for s in state.sources],
    )


async def admit_judge_request(request: Request, model: str, conversation: ConversationState | None,
                              max_conversation_chars: int | None = None) -> None:
    """Checks every ruling or cite request passes before any model call.

    Raises an HTTPException: 400 for a model this server does not offer, 413
    for a follow-up history too large to replay, 429 over the rate limit or
    the daily budget.
    """
    rails = guardrails_of(request)
    rails.check_model(model)
    rails.check_conversation(conversation, max_conversation_chars)
    if rails.limits.daily_budget_usd > 0:
        loop = asyncio.get_event_loop()
        spent = await loop.run_in_executor(None, usage_log_of(request).spent_today)
        rails.check_budget(spent)
    rails.check_rate(request, rails.judge_limiter)


def record_usage(request: Request, mode: str, model: str | None, started: float, *, tokens=None,
                 cost_usd=None, status: int = 200, question: str = "", followup: bool = False) -> None:
    """Append a request to the usage log; a logging failure never fails the request."""
    try:
        usage_log_of(request).record(UsageRecord(
            user=user_of(request), mode=mode, model=model, tokens=tokens, cost_usd=cost_usd,
            elapsed_ms=round((time.perf_counter() - started) * 1000), status=status,
            question_chars=len(question), followup=followup,
        ))
    except Exception as e:  # pragma: no cover
        logger.error("Could not record usage: %s", e)


def register_routes(app: FastAPI) -> None:
    @app.get("/api/health", response_model=HealthResponse)
    async def health_check() -> HealthResponse:
        """Health check endpoint."""
        return HealthResponse()

    @app.get("/api/me", response_model=MeResponse)
    async def me(request: Request) -> MeResponse:
        """Who is signed in, and which models this server offers."""
        return MeResponse(
            email=user_of(request),
            auth_enabled=request.app.state.auth_enabled,
            allowed_models=list(guardrails_of(request).limits.allowed_models),
        )

    @app.get("/api/stats", response_model=StatsResponse)
    async def stats() -> StatsResponse:
        """Get vector store statistics."""
        if _store is None:
            return StatsResponse(total_sections=0, index_loaded=False)

        count = _store.get_stats()["section_count"]
        return StatsResponse(total_sections=count, index_loaded=True)

    @app.post("/api/ask")
    async def ask_streaming(request: Request, body: AskRequest):
        """Ask a rules question with streaming response (SSE).

        With `conversation` set, the question is a follow-up to that conversation.
        """
        await admit_judge_request(request, body.model, body.conversation)
        rails = guardrails_of(request)
        slots = judge_slots(request)
        started = time.perf_counter()

        async def event_generator():
            usage = {}
            status = 200
            async with slots:
                try:
                    async for event in stream_rules_question(
                        question=body.question,
                        n_results=body.n_results,
                        model=body.model,
                        rerank=body.rerank,
                        use_tools=body.use_tools,
                        reranker_model=body.reranker_model,
                        verbose=rails.verbose(body.verbose),
                        timing=body.timing,
                        conversation=to_conversation(body.conversation),
                    ):
                        if event["event"] in ("done", "error") and "usage" in event["data"]:
                            usage = event["data"]["usage"]
                        if event["event"] == "error":
                            status = 500
                        yield {"event": event["event"], "data": json.dumps(event["data"])}
                except Exception as e:
                    status = 500
                    yield {"event": "error", "data": json.dumps({"message": str(e)})}
                finally:
                    record_usage(request, "ruling", body.model, started, tokens=usage.get("tokens"),
                                 cost_usd=usage.get("cost_usd"), status=status, question=body.question,
                                 followup=body.conversation is not None)

        return EventSourceResponse(event_generator())

    @app.post("/api/lookup", response_model=LookupResponse)
    async def lookup(request: Request, body: LookupRequest) -> LookupResponse:
        """Look up the rules behind a question: ranked sections with snippets, no ruling.

        Runs the same search and reranking as `/api/ask` and returns the
        sections directly, each with the passage most relevant to the question.
        """
        rails = guardrails_of(request)
        rails.check_rate(request, rails.lookup_limiter)
        loop = asyncio.get_event_loop()
        start = time.perf_counter()
        status = 200
        try:
            results = await loop.run_in_executor(
                None,
                lambda: lookup_rules(
                    body.question,
                    n_results=body.n_results,
                    rerank=body.rerank,
                    reranker_model=body.reranker_model,
                    store=get_store(),
                    extractive=body.extractive,
                    verbose=rails.verbose(body.verbose),
                ),
            )
        except Exception:
            status = 500
            raise
        finally:
            record_usage(request, "lookup", "haiku" if body.extractive else None, start,
                         status=status, question=body.question)
        return LookupResponse(
            question=body.question,
            results=results,
            search_ms=round((time.perf_counter() - start) * 1000),
        )

    @app.post("/api/cite", response_model=CiteResponse)
    async def cite(request: Request, body: CiteRequest) -> CiteResponse:
        """Run the judge's research for a question and return verified verbatim quotations, no ruling.

        The model searches and follows links as for `/api/ask`, then its
        citations are checked against the section text; quotes that are not
        verbatim are dropped.
        """
        await admit_judge_request(request, body.model, body.conversation)
        rails = guardrails_of(request)
        loop = asyncio.get_event_loop()
        start = time.perf_counter()
        result = None
        status = 200
        try:
            async with judge_slots(request):
                result = await loop.run_in_executor(
                    None,
                    lambda: cite_rules(
                        body.question,
                        n_results=body.n_results,
                        model=body.model,
                        verbose=rails.verbose(body.verbose),
                        rerank=body.rerank,
                        use_tools=body.use_tools,
                        reranker_model=body.reranker_model,
                        store=get_store(),
                        conversation=to_conversation(body.conversation),
                    ),
                )
        except Exception:
            status = 500
            raise
        finally:
            record_usage(request, "cite", body.model, start,
                         tokens=result.tokens if result else None,
                         cost_usd=result.cost_usd if result else None,
                         status=status, question=body.question, followup=body.conversation is not None)
        return CiteResponse(
            question=body.question,
            citations=result.citations,
            missing=result.missing,
            dropped=result.dropped,
            unparsed=result.unparsed,
            raw=result.raw,
            sources=result.sources,
            conversation=ConversationState(
                messages=result.conversation.messages,
                sources=result.conversation.sources,
            ) if result.conversation else None,
            elapsed_ms=round((time.perf_counter() - start) * 1000),
        )

    @app.post("/api/build", response_model=BuildResponse)
    async def build(request: Request, body: BuildRequest) -> BuildResponse:
        """Survey the character options for a goal and propose builds.

        The model browses the options index by effect, reads every option it
        names, and returns a cited survey plus up to three builds; each
        build's feats are then checked mechanically. A follow-up
        (`conversation` set) revises the answer. 60-130s and $0.20-0.45 with
        Sonnet, so it runs under the judge slots and budget like a ruling.
        """
        rails = guardrails_of(request)
        await admit_judge_request(request, body.model, body.conversation,
                                  max_conversation_chars=rails.limits.max_build_conversation_chars)
        loop = asyncio.get_event_loop()
        start = time.perf_counter()
        result = None
        status = 200
        try:
            async with judge_slots(request):
                index = await loop.run_in_executor(None, get_options)
                result = await loop.run_in_executor(
                    None,
                    lambda: build_character(
                        body.question,
                        model=body.model,
                        verbose=rails.verbose(body.verbose),
                        store=get_store(),
                        options=index,
                        conversation=to_conversation(body.conversation),
                        level=body.level,
                    ),
                )
                legality = [check_build_legality(b, index) for b in result.builds]
        except Exception:
            status = 500
            raise
        finally:
            record_usage(request, "build", body.model, start,
                         tokens=result.tokens if result else None,
                         cost_usd=result.cost_usd if result else None,
                         status=status, question=body.question, followup=body.conversation is not None)
        return BuildResponse(
            question=body.question,
            survey=result.text,
            builds=result.builds,
            legality=legality,
            builds_unparsed=result.builds_unparsed,
            citations=result.citations,
            sources=result.sources,
            conversation=ConversationState(
                messages=result.conversation.messages,
                sources=result.conversation.sources,
            ) if result.conversation else None,
            tool_calls=result.tool_calls,
            elapsed_ms=round((time.perf_counter() - start) * 1000),
        )

    @app.post("/api/ask/sync", response_model=AskResponse)
    async def ask_sync(request: Request, body: AskRequest) -> AskResponse:
        """Ask a rules question with non-streaming JSON response.

        This endpoint uses the existing synchronous ask_rules_question function,
        which is simpler but doesn't provide streaming updates.
        """
        await admit_judge_request(request, body.model, body.conversation)
        rails = guardrails_of(request)
        loop = asyncio.get_event_loop()
        start = time.perf_counter()
        answer = None
        status = 200
        try:
            async with judge_slots(request):
                answer = await loop.run_in_executor(
                    None,
                    lambda: answer_rules_question(
                        question=body.question,
                        n_results=body.n_results,
                        model=body.model,
                        verbose=rails.verbose(body.verbose),
                        rerank=body.rerank,
                        use_tools=body.use_tools,
                        reranker_model=body.reranker_model,
                        store=get_store(),
                        conversation=to_conversation(body.conversation),
                    ),
                )
        except Exception:
            status = 500
            raise
        finally:
            record_usage(request, "ruling", body.model, start,
                         tokens=answer.tokens if answer else None,
                         cost_usd=answer.cost_usd if answer else None,
                         status=status, question=body.question, followup=body.conversation is not None)

        return AskResponse(
            answer=answer.text,
            question=body.question,
            citations=answer.citations,
            sources=answer.sources,
            conversation=ConversationState(
                messages=answer.conversation.messages,
                sources=answer.conversation.sources,
            ),
        )

    # Static file serving for frontend
    if STATIC_DIR.exists():
        static_root = STATIC_DIR.resolve()
        # Mount static assets (JS, CSS, etc.)
        assets_dir = STATIC_DIR / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            """Serve the SPA for all non-API routes."""
            # Don't serve SPA for API routes (should never reach here, but just in case)
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")

            # Serve a built file only when its resolved path stays under the
            # static directory. `STATIC_DIR / full_path` alone is not safe:
            # pathlib drops the left side for an absolute right side, so
            # `//etc/passwd` became `/etc/passwd`, and `..` segments are not
            # collapsed, so `/../../.env` read the repo's .env.
            file_path = (STATIC_DIR / full_path.lstrip("/")).resolve()
            try:
                file_path.relative_to(static_root)
            except ValueError:
                raise HTTPException(status_code=404, detail="Not found")
            if file_path.is_file():
                return FileResponse(file_path)

            # Otherwise serve index.html for SPA routing. It is sent with
            # no-cache so a rebuild shows up on a normal reload: without a
            # Cache-Control header browsers cache it heuristically by age, and
            # a months-old index.html kept pointing at a stale bundle. The
            # hashed assets it references can be cached indefinitely.
            index_path = STATIC_DIR / "index.html"
            if index_path.exists():
                return FileResponse(index_path, headers={"Cache-Control": "no-cache"})

            raise HTTPException(status_code=404, detail="Frontend not built")


# The application uvicorn serves (`pfruleslawyer.web.app:app`), configured
# from the environment.
app = create_app()
