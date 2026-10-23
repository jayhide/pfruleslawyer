"""FastAPI application for the Pathfinder Rules Lawyer API."""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from pfruleslawyer.rag import Conversation, answer_rules_question
from pfruleslawyer.rag.cite import cite_rules
from pfruleslawyer.rag.lookup import lookup_rules
from pfruleslawyer.search import RulesVectorStore
from pfruleslawyer.search import snippets
from pfruleslawyer.web.models import (
    AskRequest,
    AskResponse,
    CiteRequest,
    CiteResponse,
    ConversationState,
    HealthResponse,
    LookupRequest,
    LookupResponse,
    StatsResponse,
)

logger = logging.getLogger(__name__)
from pfruleslawyer.web.streaming import get_store, stream_rules_question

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
    yield
    # Cleanup on shutdown
    _store = None


app = FastAPI(
    title="Pathfinder Rules Lawyer API",
    description="RAG-powered Pathfinder 1e rules assistant",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/api/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Health check endpoint."""
    return HealthResponse()


@app.get("/api/stats", response_model=StatsResponse)
async def stats() -> StatsResponse:
    """Get vector store statistics."""
    if _store is None:
        return StatsResponse(total_sections=0, index_loaded=False)

    count = _store.get_stats()["section_count"]
    return StatsResponse(total_sections=count, index_loaded=True)


def to_conversation(state: ConversationState | None) -> Conversation | None:
    """The RAG module's conversation record for a request's conversation state."""
    if state is None:
        return None
    return Conversation(
        messages=state.messages,
        sources=[s.model_dump() for s in state.sources],
    )


@app.post("/api/ask")
async def ask_streaming(request: AskRequest):
    """Ask a rules question with streaming response (SSE).

    With `conversation` set, the question is a follow-up to that conversation.
    """

    async def event_generator():
        try:
            async for event in stream_rules_question(
                question=request.question,
                n_results=request.n_results,
                model=request.model,
                rerank=request.rerank,
                use_tools=request.use_tools,
                reranker_model=request.reranker_model,
                verbose=request.verbose,
                timing=request.timing,
                conversation=to_conversation(request.conversation),
            ):
                yield {"event": event["event"], "data": json.dumps(event["data"])}
        except Exception as e:
            yield {"event": "error", "data": json.dumps({"message": str(e)})}

    return EventSourceResponse(event_generator())


@app.post("/api/lookup", response_model=LookupResponse)
async def lookup(request: LookupRequest) -> LookupResponse:
    """Look up the rules behind a question: ranked sections with snippets, no ruling.

    Runs the same search and reranking as `/api/ask` and returns the
    sections directly, each with the passage most relevant to the question.
    """
    loop = asyncio.get_event_loop()
    start = time.perf_counter()
    results = await loop.run_in_executor(
        None,
        lambda: lookup_rules(
            request.question,
            n_results=request.n_results,
            rerank=request.rerank,
            reranker_model=request.reranker_model,
            store=get_store(),
            extractive=request.extractive,
            verbose=request.verbose,
        ),
    )
    return LookupResponse(
        question=request.question,
        results=results,
        search_ms=round((time.perf_counter() - start) * 1000),
    )


@app.post("/api/cite", response_model=CiteResponse)
async def cite(request: CiteRequest) -> CiteResponse:
    """Run the judge's research for a question and return verified verbatim quotations, no ruling.

    The model searches and follows links as for `/api/ask`, then its
    citations are checked against the section text; quotes that are not
    verbatim are dropped.
    """
    loop = asyncio.get_event_loop()
    start = time.perf_counter()
    result = await loop.run_in_executor(
        None,
        lambda: cite_rules(
            request.question,
            n_results=request.n_results,
            model=request.model,
            verbose=request.verbose,
            rerank=request.rerank,
            use_tools=request.use_tools,
            reranker_model=request.reranker_model,
            store=get_store(),
            conversation=to_conversation(request.conversation),
        ),
    )
    return CiteResponse(
        question=request.question,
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


@app.post("/api/ask/sync", response_model=AskResponse)
async def ask_sync(request: AskRequest) -> AskResponse:
    """Ask a rules question with non-streaming JSON response.

    This endpoint uses the existing synchronous ask_rules_question function,
    which is simpler but doesn't provide streaming updates.
    """
    loop = asyncio.get_event_loop()
    answer = await loop.run_in_executor(
        None,
        lambda: answer_rules_question(
            question=request.question,
            n_results=request.n_results,
            model=request.model,
            verbose=False,
            rerank=request.rerank,
            use_tools=request.use_tools,
            reranker_model=request.reranker_model,
            store=_store,
            conversation=to_conversation(request.conversation),
        ),
    )

    return AskResponse(
        answer=answer.text,
        question=request.question,
        citations=answer.citations,
        sources=answer.sources,
        conversation=ConversationState(
            messages=answer.conversation.messages,
            sources=answer.conversation.sources,
        ),
    )


# Static file serving for frontend
if STATIC_DIR.exists():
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

        # Check if it's a static file that exists
        file_path = STATIC_DIR / full_path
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
