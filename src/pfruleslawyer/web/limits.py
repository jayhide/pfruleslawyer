"""Server-side guardrails on what a request may ask for and how often.

The client chooses the model, the number of results and sends the follow-up
conversation back; a shared deployment must not let that run up the bill.
Everything here is configured by environment variable and is off (unlimited)
when unset, so local development and the tests behave as before:

- ``PFRULES_ALLOWED_MODELS``: comma-separated model aliases a request may
  name (``sonnet,haiku``). Unset: every alias in ``MODEL_IDS``.
- ``PFRULES_MAX_CONVERSATION_MESSAGES`` / ``PFRULES_MAX_CONVERSATION_CHARS``:
  caps on a follow-up's history (defaults 60 messages, 400,000 chars, about
  100k tokens). The history is replayed as input tokens on every follow-up.
- ``PFRULES_MAX_BUILD_CONVERSATION_CHARS``: the character cap for builder
  follow-ups instead (default 800,000): one build reads up to 60 options and
  its history alone can come close to 400,000.
- ``PFRULES_RATE_PER_MINUTE`` / ``PFRULES_RATE_PER_HOUR``: judge requests
  (ruling, cite) one user may make. ``PFRULES_LOOKUP_RATE_PER_MINUTE`` is the
  same for lookups, which make no model call.
- ``PFRULES_DAILY_BUDGET_USD``: once the usage log shows this much spent
  since midnight UTC, judge requests get a 429 until tomorrow.
- ``PFRULES_MAX_CONCURRENT_JUDGE``: simultaneous judge runs (default 3);
  further requests wait their turn rather than fail.
- ``PFRULES_ALLOW_VERBOSE``: set to ``0`` to ignore the client's ``verbose``
  flag (it only writes to the server log).
- ``PFRULES_MAX_BODY_BYTES``: the largest request body an ``/api/`` write may
  declare (default 2,000,000; a conversation at either character cap fits).
  Checked from ``Content-Length`` before the body is read: the other caps run
  only after the whole body has been parsed into memory, and neither uvicorn
  nor Cloudflare (100MB) limits it otherwise.

``install()`` adds the middleware that enforces the body cap and two request
hygiene rules on ``/api/`` writes: the body must be declared
``application/json`` (FastAPI parses JSON from a body with no content type at
all, which a cross-site page can send with a typeless Blob), and a request a
browser marks ``Sec-Fetch-Site: cross-site`` is refused. Together with the
Access cookie that is the cross-site request forgery defence.

Users are keyed by the Access email when authentication is on, otherwise by
client address.
"""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from pfruleslawyer.rag import MODEL_IDS
from pfruleslawyer.web.auth import user_of


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


@dataclass
class ServerLimits:
    allowed_models: tuple[str, ...] = tuple(MODEL_IDS)
    max_conversation_messages: int = 60
    max_conversation_chars: int = 400_000
    max_build_conversation_chars: int = 800_000
    rate_per_minute: int = 0          # 0 = unlimited
    rate_per_hour: int = 0
    lookup_rate_per_minute: int = 0
    daily_budget_usd: float = 0.0     # 0 = unlimited
    max_concurrent_judge: int = 3
    allow_verbose: bool = True
    max_body_bytes: int = 2_000_000

    @classmethod
    def from_env(cls) -> "ServerLimits":
        raw_models = os.environ.get("PFRULES_ALLOWED_MODELS", "").strip()
        models = tuple(m.strip() for m in raw_models.split(",") if m.strip()) if raw_models else tuple(MODEL_IDS)
        unknown = [m for m in models if m not in MODEL_IDS]
        if unknown:
            raise ValueError(f"PFRULES_ALLOWED_MODELS names unknown model(s): {', '.join(unknown)}")
        return cls(
            allowed_models=models,
            max_conversation_messages=_env_int("PFRULES_MAX_CONVERSATION_MESSAGES", cls.max_conversation_messages),
            max_conversation_chars=_env_int("PFRULES_MAX_CONVERSATION_CHARS", cls.max_conversation_chars),
            max_build_conversation_chars=_env_int("PFRULES_MAX_BUILD_CONVERSATION_CHARS",
                                                  cls.max_build_conversation_chars),
            rate_per_minute=_env_int("PFRULES_RATE_PER_MINUTE", 0),
            rate_per_hour=_env_int("PFRULES_RATE_PER_HOUR", 0),
            lookup_rate_per_minute=_env_int("PFRULES_LOOKUP_RATE_PER_MINUTE", 0),
            daily_budget_usd=_env_float("PFRULES_DAILY_BUDGET_USD", 0.0),
            max_concurrent_judge=max(1, _env_int("PFRULES_MAX_CONCURRENT_JUDGE", cls.max_concurrent_judge)),
            allow_verbose=os.environ.get("PFRULES_ALLOW_VERBOSE", "1").strip().lower() not in ("0", "false", "no"),
            max_body_bytes=max(1, _env_int("PFRULES_MAX_BODY_BYTES", cls.max_body_bytes)),
        )


class RateLimiter:
    """Sliding-window request counter per key, for several windows at once.

    ``windows`` maps a window length in seconds to the number of requests
    allowed in it; a 0 limit means unlimited. In-memory: fine for the one
    process this server runs as.
    """

    def __init__(self, windows: dict[int, int]):
        self.windows = {secs: n for secs, n in windows.items() if n > 0}
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.windows)

    def check(self, key: str, now: float | None = None) -> int | None:
        """Record a request for ``key``; return seconds to wait if it is over a limit, else None."""
        if not self.windows:
            return None
        now = time.monotonic() if now is None else now
        longest = max(self.windows)
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > longest:
                hits.popleft()
            for secs, limit in self.windows.items():
                recent = [t for t in hits if now - t <= secs]
                if len(recent) >= limit:
                    return max(1, int(secs - (now - recent[0])) + 1)
            hits.append(now)
        return None


@dataclass
class Guardrails:
    """The configured limits plus the state that enforces them."""

    limits: ServerLimits
    judge_limiter: RateLimiter = field(init=False)
    lookup_limiter: RateLimiter = field(init=False)

    def __post_init__(self):
        self.judge_limiter = RateLimiter({60: self.limits.rate_per_minute, 3600: self.limits.rate_per_hour})
        self.lookup_limiter = RateLimiter({60: self.limits.lookup_rate_per_minute})

    # --- request validation -------------------------------------------------

    def check_model(self, model: str) -> None:
        if model not in self.limits.allowed_models:
            raise HTTPException(
                status_code=400,
                detail=f"Model '{model}' is not available here; choose one of: {', '.join(self.limits.allowed_models)}",
            )

    def check_conversation(self, conversation, max_chars: int | None = None) -> None:
        """Reject a follow-up history too large to replay cheaply.

        `max_chars` replaces the general character cap (the builder has its own).
        """
        if conversation is None:
            return
        messages = conversation.messages
        if len(messages) > self.limits.max_conversation_messages:
            raise HTTPException(
                status_code=413,
                detail=f"This conversation is too long to continue ({len(messages)} turns); start a new question",
            )
        size = conversation_chars(messages)
        if size > (self.limits.max_conversation_chars if max_chars is None else max_chars):
            raise HTTPException(
                status_code=413,
                detail="This conversation is too large to continue; start a new question",
            )

    def verbose(self, requested: bool) -> bool:
        return bool(requested) and self.limits.allow_verbose

    # --- rate and budget ----------------------------------------------------

    def check_rate(self, request: Request, limiter: RateLimiter) -> None:
        if not limiter.enabled:
            return
        wait = limiter.check(request_key(request))
        if wait is not None:
            raise HTTPException(
                status_code=429,
                detail=f"You are asking faster than this server allows; try again in about {wait} seconds",
                headers={"Retry-After": str(wait)},
            )

    def check_budget(self, spent_today: float) -> None:
        budget = self.limits.daily_budget_usd
        if budget > 0 and spent_today >= budget:
            raise HTTPException(
                status_code=429,
                detail="Today's budget for rulings is spent; lookup mode still works, and rulings return tomorrow",
            )


def request_key(request: Request) -> str:
    """Who a request counts against: the signed-in user, else the client address."""
    user = user_of(request)
    if user:
        return f"user:{user}"
    client = request.client.host if request.client else "unknown"
    return f"ip:{client}"


def conversation_chars(messages: list) -> int:
    """Rough size of a message history, counting every string in it."""
    total = 0
    stack = list(messages)
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            total += len(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return total


# --- request checks before the body is read ---------------------------------

WRITE_METHODS = ("POST", "PUT", "PATCH")


def is_json_content_type(value: str | None) -> bool:
    """Whether a Content-Type header declares JSON (``application/json`` or ``+json``, parameters ignored)."""
    if not value:
        return False
    media = value.split(";", 1)[0].strip().lower()
    return media == "application/json" or media.endswith("+json")


def install(app, limits: ServerLimits) -> None:
    """Add the middleware that checks ``/api/`` writes before their body is read.

    - ``Sec-Fetch-Site: cross-site`` is refused (403): the API is only ever
      called by the SPA on the same origin. Browsers set this header on every
      request; curl and old browsers do not, and are let through.
    - The body must be declared JSON (415). FastAPI would otherwise parse a
      body with no content type, the one shape a cross-site page can send
      without a CORS preflight.
    - The body must declare its length (411) and stay under
      ``max_body_bytes`` (413). Every other cap runs after the body is parsed.
    """

    @app.middleware("http")
    async def request_checks(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.method in WRITE_METHODS:
            if request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
                return JSONResponse({"detail": "Cross-site requests are not accepted"}, status_code=403)
            if not is_json_content_type(request.headers.get("content-type")):
                return JSONResponse({"detail": "Request body must be application/json"}, status_code=415)
            length = request.headers.get("content-length")
            if length is None:
                return JSONResponse({"detail": "Content-Length required"}, status_code=411)
            try:
                size = int(length)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
            if size > limits.max_body_bytes:
                return JSONResponse(
                    {"detail": "Request too large; start a new question"}, status_code=413
                )
        return await call_next(request)
