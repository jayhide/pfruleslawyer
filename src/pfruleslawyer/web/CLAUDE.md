# Web Module

FastAPI REST API for the Pathfinder Rules Lawyer with integrated frontend serving.

## Files

- `app.py` - FastAPI application with routes and static file serving
- `models.py` - Pydantic request/response models
- `streaming.py` - Async streaming logic for agentic loop; also owns the process-wide `RulesVectorStore` (`get_store()`)
- `auth.py` - Cloudflare Access JWT verification middleware (off unless configured)
- `limits.py` - Server-side guardrails: model allowlist, follow-up size caps, rate limits, daily budget, judge concurrency
- `usage.py` - SQLite usage log (`data/usage.db`): who asked what, tokens, cost

## Authentication and guardrails

The server is built by `create_app(limits, verifier, usage_log)`; the module-level `app` uvicorn serves is `create_app()` configured from the environment, and tests build their own with fakes. See `docs/deployment-plan.md` for why these exist and `deploy/README.md` for the setup outside the repo.

**Cloudflare Access (`auth.py`).** With `PFRULES_ACCESS_TEAM_DOMAIN` and `PFRULES_ACCESS_AUD` set, every request (the SPA included) must carry the JWT Cloudflare Access puts in the `Cf-Access-Jwt-Assertion` header or the `CF_Authorization` cookie. `AccessVerifier` checks the RS256 signature against the team's JWKS (`<team>/cdn-cgi/access/certs`, cached, refetched on an unknown key id or after six hours), the `aud` claim against the application's AUD tag, the issuer and expiry. Failures are 401 with a "reload to sign in" hint; a key fetch failure is 503, never an open door. The verified email lands in `request.state.user` (`auth.user_of()`). With either variable unset the middleware is off and requests are anonymous: local development mode, and `pfrules-server` warns when it binds to a non-localhost address in that state.

**Limits (`limits.py`).** `ServerLimits.from_env()` reads `PFRULES_ALLOWED_MODELS` (default: all), `PFRULES_MAX_CONVERSATION_MESSAGES` / `PFRULES_MAX_CONVERSATION_CHARS` (60 / 400,000), `PFRULES_MAX_BUILD_CONVERSATION_CHARS` (800,000; replaces the character cap for `/api/build`, where one build's history is estimated at up to about 350,000 characters), `PFRULES_RATE_PER_MINUTE` / `PFRULES_RATE_PER_HOUR` (judge requests per user; 0 = unlimited), `PFRULES_LOOKUP_RATE_PER_MINUTE`, `PFRULES_DAILY_BUDGET_USD` (0 = unlimited), `PFRULES_MAX_CONCURRENT_JUDGE` (3), `PFRULES_ALLOW_VERBOSE` (`0` ignores the client's `verbose` flag) and `PFRULES_MAX_BODY_BYTES` (2,000,000). `PFRULES_PRELOAD_OPTIONS` (default `1`) is not a limit but sits with them: `0` skips loading the builder's options index at startup (see "Build"). `Guardrails` enforces them: `/api/ask`, `/api/ask/sync` and `/api/cite` go through `admit_judge_request()` before any model call (400 for a model not offered, 413 for a follow-up history over the caps, 429 with `Retry-After` over the per-user sliding-window rate limit or once today's logged spend reaches the budget) and then run under an `asyncio.Semaphore` so bursts queue instead of fanning out. `/api/lookup` has its own rate limit and no budget check: it makes no model call. Requests are keyed by the Access email, else client address. `question` is capped at 2,000 characters on every request model (422).

**Request checks (`limits.install()`).** A middleware inside the authentication layer checks every `/api/` write (POST, PUT, PATCH) before its body is read: a request a browser marks `Sec-Fetch-Site: cross-site` is refused (403); the body must be declared `application/json` (415: FastAPI parses JSON from a body with no content type at all, which is the one shape a cross-site page can send without a CORS preflight, so this plus the cross-site check is the CSRF defence for the Access cookie); and the body must declare a `Content-Length` (411) under `max_body_bytes` (413). The size check matters because every other cap runs only after pydantic has parsed the whole body into memory, and neither uvicorn nor Cloudflare (100MB) limits request bodies otherwise. The default 2,000,000 bytes fits a conversation at the 400,000-char cap.

**Static files.** `serve_spa` serves a file from `data/static/` only when its resolved path stays under that directory; otherwise it serves `index.html` for client-side routes. Without the check `//etc/passwd` and `/../../.env` were served (pathlib drops the left side of a join for an absolute right side and does not collapse `..`). `tests/unit/test_web_guardrails.py` calls the ASGI app directly with those raw paths, since HTTP clients normalise them away.

**Usage log (`usage.py`).** Every judge and lookup request is appended to `requests` in the SQLite file `PFRULES_USAGE_DB` (default `data/usage.db`): timestamp, user, mode (`ruling`, `cite`, `lookup`, `build`), model, token counts, `cost_usd`, elapsed ms, status, question length, follow-up flag. Token counts come from `RulesAnswer.tokens` / `CiteResult.tokens` and, for the stream, the `usage` field of the `done`/`error` event. A refused request (400/413/429) is not logged; a failed one is logged with status 500. `UsageLog.spent_today()` feeds the daily budget and `pfrules-server --usage [DAYS]` prints `summary()` by user and mode. Lookups log a zero cost (the optional Haiku quote tier is about a tenth of a cent).

## Shared vector store

`streaming.get_store()` builds one `RulesVectorStore`, calls `warmup()` on it (indices, lemmatizer, embedding model), and returns the same instance for every request. `app.py`'s lifespan calls it at startup so the first request is warm (and then `get_options()` for the builder's options index, unless `PFRULES_PRELOAD_OPTIONS=0`), and `/api/stats`, `/api/ask/sync`, `/api/lookup` and `/api/cite` use the same instance. The lifespan also calls `snippets.warmup()` to load the ms-marco cross-encoder that lookup mode scores passages with (about 2s); if that fails the server still starts and snippets fall back to the retrieval's passages. Building a store per request used to reload about 55MB of JSON and the ONNX model on every question (about 500ms).

## Frontend

The app serves the React frontend from `data/static/` when the build exists. Build the frontend with:

```bash
cd frontend && npm run build
```

Then access the web UI at `http://localhost:8000/`.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/ask` | Ask question (SSE streaming) |
| POST | `/api/ask/sync` | Ask question (JSON response) |
| POST | `/api/lookup` | Look up the rules: ranked sections with snippets, no ruling (JSON) |
| POST | `/api/cite` | The judge's research as verified verbatim quotations, no ruling (JSON) |
| POST | `/api/build` | Character builder: option survey with citations plus proposed builds and their legality check (JSON) |
| GET | `/api/health` | Health check |
| GET | `/api/me` | Signed-in user (null when auth is off), `auth_enabled`, `allowed_models` |
| GET | `/api/stats` | Vector store statistics |

## Streaming

The `/api/ask` endpoint uses Server-Sent Events (SSE) to stream responses as they're generated. Events:

- `sources` - The sections the judge holds at the start of the question, as source records (see below): the initial search's for a new question, everything delivered so far for a follow-up
- `text` - Text chunk from Claude
- `tool_call` - Claude is calling a tool (search_rules or follow_link)
- `tool_result` - Tool execution completed; carries `sources` (search_rules) or `source` (follow_link) records for newly delivered sections
- `citations` - Emitted once, just before the final `turn_complete`: the source records the answer's `[Sn]` markers name, in order of first citation
- `timing` - Timing data for an operation (when `timing=true`)
- `timing_summary` - Final timing summary with all operations
- `turn_complete` - Agentic turn finished, with `is_final` flag indicating if this was the final answer or intermediate reasoning
- At the tool-call limit (5 per question, same as the CLI) the stream does not end in an `error`: the refused turn's `tool_use` blocks are closed with `tool_limit_results()`, a `turn_complete` with `is_final: false` is emitted, and the judge gets one last turn without tools to answer from the sections it already has
- `error` - An error occurred
- `done` - Response complete (includes full API transcript for debugging, the `conversation` to pass back for a follow-up, and `usage`: `{tokens: {input, output, cache_read, cache_write}, cost_usd}` for the question's model calls; `error` events carry `usage` too)

### Follow-up questions

The server keeps no conversation state. The `done` event carries a `conversation` object, `{"messages": [...], "sources": [...]}`: the API message history (ending with the judge's answer, assistant turns as content-block dicts including any thinking blocks) and every source record delivered so far. Sending it back unchanged in the `conversation` field of the next `/api/ask` (or `/api/ask/sync`) request asks that question as a follow-up: the judge keeps the history and source numbering, runs no initial search, and uses `search_rules`/`follow_link` itself when the follow-up needs more rules. The `sources` event then carries all earlier sections, so the client can resolve `[Sn]` markers that cite them; new sections are numbered after the old ones. `/api/ask/sync` returns the same object in its `conversation` field. See `rag/CLAUDE.md` for the prompt and history rules.

`transcript.messages` and `conversation.messages` are the same list; the transcript keeps the system prompt for the debug modal, the conversation is what the client sends back.

### Source records and citations

Every section delivered to the judge is numbered once per question by the RAG module's `SourceRegistry` (see `rag/CLAUDE.md`), and the same number appears in the `# SOURCE n` heading the judge sees, in the `n` field of every source record the stream emits, and in the `[Sn]` markers in the answer text. A source record is:

```json
{"n": 4, "id": "https://www.d20pfsrd.com/gamemastering/combat/::miscellaneous_actions",
 "title": "Miscellaneous Actions", "name": "Combat Rules",
 "url": "https://www.d20pfsrd.com/gamemastering/combat/#take_5-foot_step",
 "page": "https://www.d20pfsrd.com/gamemastering/combat/", "heading": "Take 5-Foot Step"}
```

`url` deep-links to the cited heading on d20pfsrd.com. The frontend resolves `[Sn]` markers against the records it has already received, so citations render as links while the answer is still streaming, and the `citations` event tells it which subset to list as the ruling's sources.

`/api/ask/sync` returns the same records in `citations` and `sources` fields alongside `answer`.

### Done Event

The `done` event signals completion and includes the full API transcript for debugging:

```json
{
  "event": "done",
  "data": {
    "complete": true,
    "transcript": {
      "system_prompt": "You are a Pathfinder 1e rules expert...",
      "messages": [
        {"role": "user", "content": "..."},
        {"role": "assistant", "content": [...]},
        ...
      ]
    }
  }
}
```

The transcript contains:
- `system_prompt` - The full system prompt sent to Claude
- `messages` - The complete messages array including user prompts with context, assistant responses, tool_use blocks, and tool_result blocks

Assistant turns are the SDK's accumulated content blocks dumped to plain dicts. Current models emit signed `thinking` blocks alongside `text` and `tool_use`; these must be passed back unchanged on the next turn, so the loop never reconstructs assistant content by hand.

### Turn Complete Event

The `turn_complete` event helps the frontend distinguish between reasoning (text before tool calls) and the final answer. Each agentic turn emits this event:

- `is_final: false` - The text just streamed was reasoning; more tool calls will follow
- `is_final: true` - The text just streamed was the final answer

This enables the frontend to accumulate reasoning separately and display only the final answer by default.

## Usage

Start the server:
```bash
poetry run pfrules-server
poetry run pfrules-server --port 8080
poetry run pfrules-server --reload  # development mode
```

Example requests:
```bash
# Streaming
curl -X POST http://localhost:8000/api/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "How does grappling work?"}' \
  --no-buffer

# Non-streaming
curl -X POST http://localhost:8000/api/ask/sync \
  -H "Content-Type: application/json" \
  -d '{"question": "How does grappling work?"}'
```

## Request Parameters

- `question` (required) - The rules question to ask
- `conversation` (default: null) - The `conversation` from a previous answer, to ask `question` as a follow-up to it
- `n_results` (default: 7) - Number of sections to retrieve
- `model` (default: "sonnet") - Claude model: "sonnet", "opus" or "haiku"; a deployment may offer fewer (`PFRULES_ALLOWED_MODELS`, see `/api/me`), others get a 400
- `rerank` (default: true) - Use cross-encoder reranking
- `use_tools` (default: true) - Allow follow-up searches
- `reranker_model` (default: null, meaning "jev") - Reranker: "ms-marco", "bge-large", "llm-haiku", or "jev"
- `verbose` (default: false) - Print debug output to server terminal
- `timing` (default: false) - Include timing events in SSE stream

## Cite

`POST /api/cite` takes `question`, an optional `conversation` (from a previous cite response, making this a follow-up), `n_results`, `model` (`sonnet`, `opus`, `haiku`), `rerank`, `use_tools`, `reranker_model` and `verbose`. It runs `rag.cite.cite_rules()` in the executor (see `rag/CLAUDE.md`, "Cite mode"): the full judge loop with follow-up searches, returning `citations` (source records with `quotes: [{text, about, heading, url}]`, most relevant first), `missing` (what the model could not find), `dropped` (quotes rejected as not verbatim), `unparsed`/`raw` (the final message held no citations), `sources`, the `conversation` to pass back, and `elapsed_ms`. Plain JSON, not streamed: the result is structured, and the model's reasoning text is not shown. Takes 8-13s with Sonnet. The frontend's Cite mode calls it (see `frontend/CLAUDE.md`, "Cite mode").

## Build

`POST /api/build` takes `question` (the character goal, or a follow-up that revises the answer), an optional `conversation` from a previous build response, `level` (1-20, the level the builds should reach; default 12), `model` and `verbose`. It runs `rag.builder.build_character()` in the executor under the judge slots, with the same model allowlist, message cap, rate limit and daily budget as `/api/cite` and its own, larger character cap on the conversation (it is the most expensive request: 60-130s and $0.20-0.45 with Sonnet, about $0.30 on average). It returns `survey` (markdown with `[Sn]` markers), `builds` (the builder's JSON builds: name, summary, race, class, archetype, traits, `levels` with feats, items, tradeoff), `legality` (one `{name, problems}` per build from `check_build_legality()`), `builds_unparsed`, `citations`, `sources`, the `conversation` to pass back, `tool_calls` and `elapsed_ms`. Usage is logged with mode `build`. The options index (`streaming.get_options()`) is loaded at startup by the lifespan, after the snippet cross-encoder: its bge-large embedder costs about 1.3GB with torch and 2s on this machine (more from a cold disk or on CPU), and preloading keeps that off the first Build request. `PFRULES_PRELOAD_OPTIONS=0` defers the load to the first build request, for a box short on memory. A failed preload (no `options.json` yet) logs a warning and the server starts; build requests then fail with the error.

## Lookup

`POST /api/lookup` takes `question`, `n_results` (default 7), `rerank`, `reranker_model`, `extractive` (default false: have Claude Haiku pick verbatim quotes for the primary results, about 1s more) and `verbose`, runs the same search as `/api/ask` and returns the sections directly (see `rag/CLAUDE.md`, "Lookup mode"). Plain JSON; there is nothing to stream and no conversation is created.

```json
{"question": "Can I take a 5-foot step while grappled?", "search_ms": 430,
 "results": [
  {"n": 1, "id": "...::grapple", "title": "Grapple", "name": "Combat Rules",
   "url": "https://www.d20pfsrd.com/gamemastering/combat/#grapple",
   "page": "https://www.d20pfsrd.com/gamemastering/combat/", "heading": "If You Are Grappled",
   "category": "Core Rules", "description": "...", "score": 1.136, "primary": true,
   "snippet": {"text": "If you are grappled, you can attempt to break the grapple ...",
               "heading": "If You Are Grappled", "whole_section": false,
               "truncated_start": false, "truncated_end": true,
               "highlights": [[30, 37], [120, 129]], "highlight_kind": "terms", "extracted": false},
   "jev_answers": 0.93, "jev_defines": 0.41}
 ]}
```

`snippet.text` is plain text (links and markdown stripped); `highlights` are `[start, end]` character spans in it and `highlight_kind` says what they mark: `"terms"` (the question's words) or `"answer"` (the key phrases Claude Haiku marked as answering the question, only with `extractive`); `extracted` is true when the text is Haiku's verified quotes rather than the heuristic excerpt. `primary` results are the ones close enough to the top score to show expanded.

```bash
curl -X POST http://localhost:8000/api/lookup \
  -H "Content-Type: application/json" \
  -d '{"question": "Can I take a 5-foot step while grappled?", "n_results": 5}'
```

## Verbose Logging

When `verbose=true`, the server prints detailed debug information to stderr:

- **Initial search**: Query, retrieved sections with titles, sources, and score breakdowns
- **Context**: Full prompt sent to the model (in verbose mode)
- **Tool calls**: Search queries and follow_link URLs
- **Tool results**: Retrieved sections with content (in verbose mode)
- **Reasoning**: Model's reasoning text before tool calls

This mirrors the CLI's `-v` flag output. Enable via the Settings panel in the frontend or by adding `"verbose": true` to API requests.

## Timing Events

When `timing=true`, the API emits timing events for performance analysis:

```json
{"event": "timing", "data": {"operation": "vector_store_init", "duration_ms": 45}}
{"event": "timing", "data": {"operation": "initial_search", "duration_ms": 312}}
{"event": "timing", "data": {"operation": "model_call_1", "duration_ms": 2341}}
{"event": "timing", "data": {"operation": "tool_search_rules", "duration_ms": 287}}
{"event": "timing", "data": {"operation": "model_call_2", "duration_ms": 1823}}
{"event": "timing_summary", "data": {"timings": [...], "total_ms": 4808}}
```

Operations timed:
- `vector_store_init` - ChromaDB collection initialization
- `initial_search` - First vector search with reranking
- `model_call_N` - Each Claude API call
- `tool_search_rules` - search_rules tool execution
- `tool_follow_link` - follow_link tool execution
