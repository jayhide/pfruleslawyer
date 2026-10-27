"""Pydantic models for the web API."""

from typing import Literal

from pydantic import BaseModel, Field

# A rules question; anything longer is not one.
MAX_QUESTION_CHARS = 2000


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

    question: str = Field(..., min_length=1, max_length=MAX_QUESTION_CHARS, description="The rules question to ask")
    conversation: ConversationState | None = Field(
        default=None,
        description="Conversation from a previous answer; makes this question a follow-up to it",
    )
    n_results: int = Field(
        default=7, ge=1, le=20, description="Number of sections to retrieve"
    )
    model: Literal["sonnet", "opus", "haiku"] = Field(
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


class LookupRequest(BaseModel):
    """Request body for a rules lookup: search results with snippets, no judge."""

    question: str = Field(..., min_length=1, max_length=MAX_QUESTION_CHARS, description="The rules question to look up")
    n_results: int = Field(default=7, ge=1, le=20, description="Number of sections to return")
    rerank: bool = Field(default=True, description="Whether to rerank the retrieval candidates")
    reranker_model: Literal["ms-marco", "bge-large", "llm-haiku", "jev"] | None = Field(
        default=None, description="Reranker model (default: jev)"
    )
    extractive: bool = Field(
        default=False,
        description="Have Claude Haiku pick verbatim quotes for the primary results (adds a model call)",
    )
    verbose: bool = Field(default=False, description="Print timing to server logs")


class Snippet(BaseModel):
    """The part of a section shown for a lookup result (plain text)."""

    text: str
    heading: str | None = Field(default=None, description="Sub-heading the snippet sits under, if any")
    whole_section: bool = Field(default=False, description="The text is the entire section")
    truncated_start: bool = False
    truncated_end: bool = False
    highlights: list[list[int]] = Field(
        default_factory=list, description="[start, end] character spans of query terms in text"
    )
    highlight_kind: Literal["terms", "answer"] = Field(
        default="terms",
        description="What the highlights mark: the question's terms, or the key phrases Claude Haiku marked as answering it",
    )
    extracted: bool = Field(default=False, description="The text is verbatim quotes chosen by Claude Haiku")


class LookupResult(SourceRef):
    """One ranked section from a lookup, with its snippet."""

    category: str | None = None
    description: str = ""
    score: float = 0.0
    primary: bool = Field(default=False, description="Close enough to the top score to show expanded")
    snippet: Snippet
    jev_answers: float | None = Field(default=None, description="Jev: P(contains the answering rules text)")
    jev_defines: float | None = Field(default=None, description="Jev: P(defines a key term of the question)")


class LookupResponse(BaseModel):
    """Lookup results, best first."""

    question: str
    results: list[LookupResult]
    search_ms: int = Field(default=0, description="Server time spent searching and building snippets")


class CiteRequest(BaseModel):
    """Request body for cite mode: the judge's research, returned as verbatim quotations."""

    question: str = Field(..., min_length=1, max_length=MAX_QUESTION_CHARS, description="The rules question")
    conversation: ConversationState | None = Field(
        default=None, description="Conversation from a previous cite response; makes this a follow-up"
    )
    n_results: int = Field(default=7, ge=1, le=20, description="Number of sections to retrieve per search")
    model: Literal["sonnet", "opus", "haiku"] = Field(default="sonnet", description="Claude model to use")
    rerank: bool = Field(default=True, description="Whether to rerank the retrieval candidates")
    use_tools: bool = Field(default=True, description="Whether to allow follow-up searches")
    reranker_model: Literal["ms-marco", "bge-large", "llm-haiku", "jev"] | None = Field(
        default=None, description="Reranker model (default: jev)"
    )
    verbose: bool = Field(default=False, description="Print verbose debug output to server logs")


class Quote(BaseModel):
    """One verified verbatim quotation."""

    text: str = Field(..., description="The rules text, exactly as it appears in the section")
    key: list[int] | None = Field(default=None, description="[start, end] span in text of the phrase the question turns on")
    about: str | None = Field(default=None, description="The model's label for what the quote covers")
    heading: str | None = Field(default=None, description="Sub-heading the quote sits under, if any")
    url: str = Field(..., description="Deep link to the quote's heading on d20pfsrd")


class CitedSource(SourceRef):
    """A section with the quotes taken from it."""

    quotes: list[Quote]


class CiteResponse(BaseModel):
    """Verified citations, most relevant first."""

    question: str
    citations: list[CitedSource]
    missing: list[str] = Field(default_factory=list, description="What the model reported it could not find")
    dropped: int = Field(default=0, description="Quotes rejected as not verbatim")
    unparsed: bool = Field(default=False, description="The model's final message held no citations")
    raw: str = Field(default="", description="The model's final message, for debugging")
    sources: list[SourceRef] = Field(default_factory=list, description="Every source the judge received")
    conversation: ConversationState | None = Field(
        default=None, description="Pass back with the next question to ask a follow-up"
    )
    elapsed_ms: int = 0


class BuildRequest(BaseModel):
    """Request body for builder mode: a character goal, surveyed and built."""

    question: str = Field(..., min_length=1, max_length=MAX_QUESTION_CHARS,
                          description="The character goal, or a follow-up that revises the builds")
    conversation: ConversationState | None = Field(
        default=None, description="Conversation from a previous build response; makes this a follow-up"
    )
    level: int | None = Field(default=None, ge=1, le=20, description="Level the builds should reach (default 12)")
    model: Literal["sonnet", "opus", "haiku"] = Field(default="sonnet", description="Claude model to use")
    verbose: bool = Field(default=False, description="Print verbose debug output to server logs")


class BuildLegality(BaseModel):
    """Problems the mechanical check found in one build's feats."""

    name: str
    problems: list[str] = Field(default_factory=list)


class BuildResponse(BaseModel):
    """The option survey (markdown with [Sn] markers) and the proposed builds."""

    question: str
    survey: str = Field(..., description="Markdown survey of the options by kind, citing sources as [Sn]")
    builds: list[dict] = Field(default_factory=list, description="Proposed builds: race, class, levels 1..N, items, tradeoff")
    legality: list[BuildLegality] = Field(default_factory=list, description="Feat legality check per build, same order")
    builds_unparsed: bool = Field(default=False, description="The model's answer held no builds block")
    citations: list[SourceRef] = Field(default_factory=list, description="Sources the survey cites, in citation order")
    sources: list[SourceRef] = Field(default_factory=list, description="Every source read")
    conversation: ConversationState | None = Field(
        default=None, description="Pass back with the next message to revise the builds"
    )
    tool_calls: int = 0
    elapsed_ms: int = 0


class HealthResponse(BaseModel):
    """Response for health check endpoint."""

    status: str = "ok"
    version: str = "0.1.0"


class StatsResponse(BaseModel):
    """Response for stats endpoint."""

    total_sections: int
    index_loaded: bool


class MeResponse(BaseModel):
    """Who is signed in and what this server lets them ask for."""

    email: str | None = Field(default=None, description="The Cloudflare Access user, or null when authentication is off")
    auth_enabled: bool = Field(default=False, description="Whether requests must carry a Cloudflare Access token")
    allowed_models: list[str] = Field(default_factory=list, description="Model aliases a request may name")
