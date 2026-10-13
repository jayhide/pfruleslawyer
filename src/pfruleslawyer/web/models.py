"""Pydantic models for the web API."""

from typing import Literal

from pydantic import BaseModel, Field


class SourceRef(BaseModel):
    """A rules section the judge received, numbered as it was cited."""

    n: int
    id: str | None = None
    title: str
    name: str
    url: str
    page: str = ""
    heading: str | None = None


class ConversationState(BaseModel):
    """A conversation with the judge, as the last answer returned it.

    The server keeps no state between requests. Pass this back unchanged
    with the next question to ask it as a follow-up.
    """

    messages: list[dict] = Field(
        ..., description="API message history, ending with the judge's last answer"
    )
    sources: list[SourceRef] = Field(
        default_factory=list, description="Every source delivered so far, in number order"
    )


class AskRequest(BaseModel):
    """Request body for asking a rules question."""

    question: str = Field(..., min_length=1, description="The rules question to ask")
    conversation: ConversationState | None = Field(
        default=None,
        description="Conversation from a previous answer; makes this question a follow-up to it",
    )
    n_results: int = Field(
        default=7, ge=1, le=20, description="Number of sections to retrieve"
    )
    model: Literal["sonnet", "opus"] = Field(
        default="sonnet", description="Claude model to use"
    )
    rerank: bool = Field(
        default=True, description="Whether to use cross-encoder reranking"
    )
    use_tools: bool = Field(
        default=True, description="Whether to allow follow-up searches"
    )
    reranker_model: Literal["ms-marco", "bge-large", "llm-haiku", "jev"] | None = Field(
        default=None, description="Reranker model (default: jev)"
    )
    verbose: bool = Field(
        default=False, description="Print verbose debug output to server logs"
    )
    timing: bool = Field(
        default=False, description="Include timing events in SSE stream"
    )


class AskResponse(BaseModel):
    """Non-streaming response for a rules question."""

    answer: str
    question: str
    citations: list[SourceRef] = Field(
        default_factory=list, description="Sources the answer cites with [Sn] markers, in citation order"
    )
    sources: list[SourceRef] = Field(
        default_factory=list, description="Every source the judge received, in number order"
    )
    conversation: ConversationState | None = Field(
        default=None, description="Pass back with the next question to ask a follow-up"
    )


class HealthResponse(BaseModel):
    """Response for health check endpoint."""

    status: str = "ok"
    version: str = "0.1.0"


class StatsResponse(BaseModel):
    """Response for stats endpoint."""

    total_sections: int
    index_loaded: bool
