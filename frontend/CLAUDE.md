# Frontend

React SPA frontend for the Pathfinder Rules Lawyer web application.

## Technology Stack

- **Framework**: React 18 with TypeScript
- **Build Tool**: Vite
- **Styling**: Tailwind CSS v4
- **Markdown**: react-markdown with remark-gfm

## Project Structure

```
frontend/
├── src/
│   ├── components/           # React components
│   │   ├── Header.tsx        # App header with settings button
│   │   ├── SettingsPanel.tsx # Slide-out settings drawer
│   │   ├── ChatContainer.tsx # Message list container
│   │   ├── QueryInput.tsx    # Question input textarea
│   │   ├── UserMessage.tsx   # User message bubble
│   │   ├── AssistantMessage.tsx # AI response with markdown
│   │   ├── RulesMarkdown.tsx # Markdown renderer that links [Sn] citation markers
│   │   ├── SourcesList.tsx   # Cited sources, then the rest of the retrieved sections
│   │   ├── LookupResults.tsx # Lookup-mode result cards with highlighted snippets
│   │   ├── CiteResults.tsx   # Cite-mode cards: verbatim quotes grouped by section
│   │   ├── BuildResults.tsx  # Build mode: option survey with citations, build level tables, prerequisite check
│   │   ├── TranscriptModal.tsx # Debug modal for API transcript
│   │   └── index.ts          # Component exports
│   ├── hooks/
│   │   ├── useSettings.ts    # Settings with localStorage persistence
│   │   ├── useServerInfo.ts  # /api/me: signed-in user and the models this server offers
│   │   └── useStreamingQuestion.ts # SSE consumer, lookup and cite requests, and chat state
│   ├── services/
│   │   └── api.ts            # API calls and SSE streaming
│   ├── types/
│   │   └── index.ts          # TypeScript definitions
│   ├── utils/
│   │   └── citations.ts      # [Sn] marker parsing and source lookup
│   ├── App.tsx               # Main application component
│   ├── main.tsx              # React entry point
│   └── index.css             # Tailwind imports and base styles
├── index.html
├── vite.config.ts
├── package.json
└── tsconfig.json
```

## Development

All scripts can be run from the project root (via root `package.json`) or from `frontend/`:

```bash
# Install dependencies (from frontend/ directory)
npm install

# Start dev server (proxies /api to localhost:8000)
npm run dev

# Build for production (includes type check)
npm run build

# Type check only (no build)
npm run type-check

# Lint code
npm run lint

# Preview production build
npm run preview
```

### Available npm Scripts

| Script | Command | Description |
|--------|---------|-------------|
| `dev` | `vite` | Start development server with HMR |
| `build` | `tsc -b && vite build` | Type check then build for production |
| `type-check` | `tsc --noEmit` | Check TypeScript types without building |
| `lint` | `eslint .` | Run ESLint on all files |
| `preview` | `vite preview` | Preview the production build locally |

### Verifying Changes

After making frontend changes, run type checking and linting:

```bash
npm run type-check && npm run lint
```

The `npm run build` command also runs type checking first via `tsc -b`.

## Build Output

Production builds are output to `../data/static/` which FastAPI serves automatically.

## API Integration

The frontend connects to the FastAPI backend:

- **POST /api/ask** - Streaming SSE endpoint for questions
- **POST /api/ask/sync** - Synchronous JSON endpoint
- **POST /api/lookup** - Lookup mode: ranked sections with snippets, JSON, no ruling
- **POST /api/cite** - Cite mode: the lawyer's research as verified verbatim quotes, JSON, no ruling
- **POST /api/build** - Build mode: option survey plus proposed builds, JSON
- **GET /api/health** - Health check
- **GET /api/me** - Signed-in user (Cloudflare Access) and `allowed_models`
- **GET /api/stats** - Vector store statistics

All calls go through `apiFetch()` in `services/api.ts`. A non-OK response becomes an `ApiError` whose message is the server's `detail` (the 400 "model not available", 413 "conversation too large", 429 rate-limit and budget messages are written for display) or a friendly default; `useStreamingQuestion` shows it in the error box. Behind Cloudflare Access an expired session is not a 401: the fetch is redirected to the login page and comes back as HTML, so `apiFetch` detects a redirect off `/api/` or an HTML body and reloads the page, which lets Cloudflare prompt for a new sign-in.

`useServerInfo()` fetches `/api/me` once. `App` drops a saved model the server does not offer back to the first allowed one, and `SettingsPanel` only lists the allowed models and shows "Signed in as …" in its footer when there is a user. Until the call answers (or against a server without the endpoint) every model is assumed available.

### SSE Event Types

The streaming endpoint sends these event types:

| Event | Data | Description |
|-------|------|-------------|
| `sources` | `{ sources: SourceInfo[] }` | Sections the judge holds at the start (initial search, or everything so far for a follow-up) |
| `text` | `{ content: string }` | Text chunk from Claude |
| `tool_call` | `{ tool: string, query?: string, url?: string }` | Tool invocation |
| `tool_result` | `{ tool: string, sources?: SourceInfo[], source?: SourceInfo, ... }` | Tool result with any newly delivered sections |
| `citations` | `{ citations: SourceInfo[] }` | The sections the final answer cites, in citation order |
| `turn_complete` | `{ is_final: boolean }` | Agentic turn finished (reasoning vs final answer) |
| `error` | `{ message: string }` | Error occurred |
| `done` | `{ complete: boolean, transcript?: Transcript, conversation?: Conversation }` | Response complete with API transcript and the conversation to send back for a follow-up |

### Follow-up questions

The server is stateless; `useStreamingQuestion` keeps the `conversation` from the last `done` event in chat state and `askQuestion(question, settings, followUp)` sends it back in the request when `followUp` is true, which makes the question a follow-up to the ruling (same sources and numbering, no fresh initial search; the lawyer searches for more itself). Once a conversation exists, `QueryInput` shows a dismissable chip above the textarea, "Following up on <the question that started the conversation>", and the placeholder reads "Ask a follow-up question...". Dismissing the chip (×) detaches the next question only: `App` holds that `detached` flag and resets it on send, so there is no sticky mode to remember. A detached question starts a fresh conversation, `UserMessage` renders a "New question" divider before it, and once its ruling arrives a new chip appears for it. "Clear chat" drops the conversation too. An aborted answer never arrives at `done`, so it is not part of the conversation the next follow-up continues.

### Lookup mode (not offered in the UI for now)

`Settings.mode` is `'ruling'` (ask the lawyer), `'lookup'` (just the rules) or `'cite'` (the lawyer's research, quoted; see below). `QueryInput` shows a Ruling/Cite switch above the textarea, persisted with the other settings. Lookup mode was removed from the hosted UI on 2026-10-24 (it added little over cite mode): the switch has no Lookup position, the settings panel has no Lookup section, and `useSettings` turns a saved `'lookup'` mode back into `'ruling'`. The code path below is still in place, as are `/api/lookup` and `pfrules --lookup`, so adding the position back to `MODES` in `QueryInput` re-enables it. In lookup mode `askQuestion` calls `lookupQuestion()` (`services/api.ts`, plain JSON) instead of the SSE stream, shows a "Searching the rules…" line while it runs, and appends an assistant message whose `lookup` field holds the `LookupResultInfo[]`; `ChatContainer` renders that message with `LookupResults`. A lookup never sends or creates a `conversation`, so the follow-up chip is hidden and a later ruling starts fresh.

`LookupResults` renders one card per section: number, title › sub-heading as a deep link, source name, category pill, and a Jev label ("answers the question" / "defines a term") when the server supplied the probabilities. Results the server flagged `primary` start expanded; the others expand on click. `SnippetText` prints `snippet.text` as plain pre-wrapped text with the `highlights` spans wrapped in `<mark>` and ellipses where `truncated_start`/`truncated_end` are set. The mark style follows `highlight_kind`: a light wash for the question's terms, a stronger amber mark with a tooltip for the key phrases Haiku marked as answering the question. A pill marks snippets with `extracted` set: "quoted by Haiku", or "quoted by Haiku, answer marked" when the highlights are answer phrases.

`Settings.lookup_extractive` ("Quote with Haiku" under the Lookup mode heading of the settings panel, off by default) is sent as `extractive` on `/api/lookup`: the server has Claude Haiku pick verbatim quotes for the primary results instead of the heuristic excerpt (about 1s more). It has no effect in ruling mode.

### Cite mode

In cite mode `askQuestion` calls `citeQuestion()` (`services/api.ts`, plain JSON on `/api/cite`, same request fields as a ruling including the `conversation` for a follow-up), shows a "Searching and reading the rules…" line while it runs (about ten seconds; nothing streams back), and appends an assistant message whose `cite` field holds the `CiteResponse` and whose `sources` are everything the lawyer read. The response's `conversation` becomes the chat's conversation, so the follow-up chip works as after a ruling, and a ruling can follow up on research or the other way round (the server applies the current mode's prompt to the shared history).

`CiteResults` renders one card per cited section, most relevant first: number, title › sub-heading as a deep link, source name, then each quote as an amber blockquote under the lawyer's `about` label, with its own sub-heading link when the quote sits under a different heading than the card's. Below the cards: any "Not found" notes (`missing`), a collapsed list of the sections read but not quoted, and a footer with the quote and section counts, the number of quotes the server dropped as not verbatim, and the time taken. When `unparsed` is set (the lawyer's final message held no citations) the raw message is shown in a plain bubble instead.

### Build mode

The mode switch's fourth position, Build, sends the message to `buildQuestion()` (`services/api.ts`, plain JSON on `/api/build` with `model`, `verbose` and the `conversation`), shows "Browsing feats, archetypes, traits, spells and items… this takes one to two minutes" while it runs, and appends an assistant message whose `build` field holds the `BuildResponse`. The response's `conversation` becomes the chat's conversation, so the follow-up chip revises the builds ("make it a halfling", "take it to 20"; the placeholder says so). `BuildResults` renders the survey markdown through `RulesMarkdown` (so `[Sn]` markers link to the rules text), then one card per build: race, class and archetype, summary, racial traits and traits, a level table (feats with where they come from; class features and choices), items, the trade-off, and an amber "Prerequisite check" box listing anything the server's legality check flagged. Below: the cited sources first and the rest collapsed (`SourcesList`), and a footer with counts and time. There is no target-level setting; the user says the level in the goal.

### Citations

Every `SourceInfo` carries `n`, the section's `SOURCE n` number on the server. The answer text cites sections inline as `[S2]` or `[S2, S5]`. `RulesMarkdown` rewrites those markers to `#cite-n` links before rendering and swaps in a superscript badge that links to `SourceInfo.url`, a deep link to the section heading on d20pfsrd.com (with the matched sub-heading in `heading` when there is one). The lookup uses the sources already received, so markers become links while the answer streams. `SourcesList` lists the `citations` subset first under "Cited in this ruling" and keeps the remaining retrieved sections behind a collapsed toggle. The raw text kept in state still contains the markers; only rendering changes.

## Settings

Settings are persisted to localStorage under the key `pf-rules-settings`:

- **mode**: "ruling" | "lookup" | "cite" | "build" (default: "ruling") - ask the lawyer, return the matching sections with snippets, or have the lawyer quote the rules it finds. The UI offers only ruling and cite for now; a saved "lookup" loads as "ruling"
- **lookup_extractive**: boolean (default: false) - in lookup mode, Claude Haiku picks verbatim quotes for the top results (no control in the UI while lookup is hidden)
- **model**: "sonnet" | "opus" | "haiku" (default: "sonnet") - applies to ruling and cite modes
- **n_results**: 1-20 (default: 7)
- **rerank**: boolean (default: true)
- **use_tools**: boolean (default: true)
- **reranker_model**: "ms-marco" | "bge-large" | "llm-haiku" | "jev" | null (default: null, which the server treats as "jev")
- **verbose**: boolean (default: false) - Server-side debug logging
- **show_reasoning**: boolean (default: false) - Display AI reasoning in UI
- **show_transcript**: boolean (default: false) - Show "View transcript" button on messages

## Component Details

### ChatContainer

Displays the message list with auto-scroll. Shows a welcome message when empty. During streaming, shows current turn text with pending styling when tool calls are in progress. Passes `showReasoning` and `showTranscript` settings to AssistantMessage components.

### QueryInput

Multi-line textarea with:
- Auto-resize up to 200px
- Enter to submit, Shift+Enter for newline
- Stop button during streaming
- Ruling/Cite/Build mode switch with a one-line description of the mode (Lookup hidden for now)
- "Following up on …" chip once a ruling or cite result exists, naming the question the conversation started with; its × asks the next question fresh instead

### SettingsPanel

Slide-out drawer with:
- Model selection (radio buttons: Sonnet, Opus, Haiku; only the models `/api/me` lists as allowed)
- Result count slider
- Reranking toggle
- Follow-up searches toggle
- Reranker model dropdown
- Show reasoning toggle (Debug section)
- Verbose logging toggle (Debug section)
- Show transcript toggle (Debug section)
- Reset to defaults button
- "Signed in as …" line when the server reports a Cloudflare Access user

### AssistantMessage

Renders AI responses with:
- Markdown formatting via react-markdown (through `RulesMarkdown`, which renders `[Sn]` citations as links)
- Cited sources listed first, other retrieved sections collapsed (`SourcesList`)
- Tool call badges showing searches and links
- Collapsible reasoning section (when show_reasoning enabled)
- "View transcript" button (when show_transcript enabled and transcript available)
- Pending styling during multi-turn streaming
- Streaming cursor animation

### LookupResults

Lookup-mode result list (see "Lookup mode" above): one card per section with the deep link, category, optional Jev label, and the highlighted snippet, expanded for `primary` results.

### BuildResults

Build-mode result (see "Build mode" above): the cited survey, a card per proposed build with its level table and prerequisite-check findings, the sources and a footer.

### CiteResults

Cite-mode result list (see "Cite mode" above): one card per quoted section with the verbatim quotes, labels and deep links, then not-found notes, the unquoted sections and a footer with counts and timing.

### TranscriptModal

Debug modal for viewing the full API transcript:
- Collapsible system prompt section
- Messages list with formatted content blocks (text, tool_use, tool_result)
- Copy-to-clipboard for full JSON transcript
- Close on Escape key or backdrop click
- Scrollable content for long transcripts
