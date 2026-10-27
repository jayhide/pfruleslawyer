This is a repo that serves two purposes:
1) To scrape pathfinder 1e rules and content from the https://www.d20pfsrd.com/ website
2) To use RAG over the scraped rules to provide relevant context to an llm which answers questions on pathfinder 1e rules

## Development

poetry is used to track dependencies and maintain the environment for running code

Always update the relevant CLAUDE.md files when making significant changes to the codebase.

## Project Structure

```
pfruleslawyer/
├── src/pfruleslawyer/           # Main installable package
│   ├── core/                    # Domain models & data access
│   │   ├── db.py                # HtmlCacheDB database access
│   │   └── section.py           # Section dataclass
│   ├── extraction/              # Section extraction
│   │   └── extractor.py         # SectionExtractor class
│   ├── modification/            # Markdown modification layer
│   │   ├── modifier.py          # MarkdownModifier class
│   │   └── operations.py        # Modification operations
│   ├── preprocessing/           # LLM-powered preprocessing
│   │   ├── prompts.py           # Prompt templates
│   │   ├── processor.py         # Processing functions
│   │   ├── monsters.py          # Bestiary statblock pages (monster mode)
│   │   ├── filters.py           # Content filters (first-party, has statblock)
│   │   └── from_db.py           # Config-driven processing
│   ├── search/                  # Vector search & retrieval
│   │   ├── vector_store.py      # RulesVectorStore
│   │   ├── lemmatizer.py        # Lemmatizer singleton
│   │   ├── reranker.py          # Reranker singleton
│   │   ├── snippets.py          # Snippet selection for lookup mode
│   │   ├── extractive.py        # Optional Haiku quote tier for lookup mode
│   │   ├── option_facets.py     # Character options: kinds, facets, effect text
│   │   └── options.py           # OptionsIndex: options searched by what they do (builder)
│   ├── rag/                     # RAG application logic
│   │   ├── rules_lawyer.py      # Q&A logic
│   │   ├── lookup.py            # Lookup mode: search results with snippets, no judge
│   │   ├── cite.py              # Cite mode: the judge's research as verified quotations, no ruling
│   │   └── builder.py           # Builder mode: option survey for a character goal, proposed builds, legality check
│   └── web/                     # FastAPI web server
│       ├── app.py               # FastAPI app (create_app) with frontend serving
│       ├── models.py            # Request/response models
│       ├── streaming.py         # SSE streaming logic
│       ├── auth.py              # Cloudflare Access JWT middleware
│       ├── limits.py            # Model allowlist, size caps, rate limits, daily budget
│       └── usage.py             # SQLite usage log
│
├── frontend/                    # React SPA frontend
│   ├── src/
│   │   ├── components/          # React components
│   │   ├── hooks/               # Custom hooks
│   │   ├── services/            # API service layer
│   │   └── types/               # TypeScript definitions
│   ├── vite.config.ts
│   └── package.json
│
├── cli/                         # CLI entry points
│   ├── ask.py                   # rules_lawyer CLI
│   ├── preprocess.py            # preprocessing CLI
│   ├── vectordb.py              # vector store management CLI
│   ├── db.py                    # database query CLI
│   ├── benchmark.py             # ranking benchmark CLI
│   ├── answer_benchmark.py      # answer benchmark CLI (rulings graded against accepted answers)
│   └── builder_benchmark.py     # builder benchmark CLI (options recall, survey recall, build legality)
│
├── scraper/                     # Standalone scraping pipeline
│   ├── fetch_sitemap_urls.py
│   ├── filter_urls.py
│   ├── scrape_html.py
│   ├── convert_to_markdown.py
│   ├── analyze_html.py
│   ├── analyze_urls.py
│   └── html_cache.db            # SQLite database
│
├── config/                      # Configuration files
│   ├── preprocess_config.yaml   # URL processing config
│   ├── ranking_benchmark.yaml   # hard-query cases for pfrules-bench
│   ├── tricky_questions.yaml    # hard table questions, answers unknown
│   ├── community_questions.yaml # community-sourced hard questions with accepted answers
│   ├── builder_benchmark.yaml   # character goals and the options a survey must name
│   └── class_secondary_urls.json
│
├── data/                        # Generated/runtime data
│   ├── manifests/               # Section manifests (JSON)
│   └── vectordb/                # ChromaDB passages + options + sections.json + options.json + lemmatized indices
│
├── deploy/                      # Sharing the server with friends: systemd unit, .env example, setup checklist
│
├── docs/                        # Project notes
│   ├── content-coverage-audit.md  # What d20pfsrd content is indexed, what is missing, what is skipped
│   ├── cite-mode-review-2026-10.md  # Cite mode baseline measurements, review findings, what changed
│   ├── deployment-plan.md         # Plan for sharing the web UI with friends: Cloudflare Access, server-side guardrails, WSL2 then VPS
│   └── character-builder-plan.md  # Character builder plan (2026-10-27) and what was built and measured
│
├── tests/                       # Test suite
│   ├── unit/                    # Unit tests
│   └── integration/             # Integration tests
│
├── tools/                       # Standalone utility scripts
│   └── spell_sorting/           # Spell list comparison utility
│
└── rules/                       # Legacy scraped markdown files
```

## Installation

**Prerequisites:**
- Python 3.10+
- Poetry
- Node.js 18+ (for frontend only)

```bash
# Install Python dependencies
poetry install

# Install spaCy language model
poetry run python -m spacy download en_core_web_sm
```

## Quick Start

```bash
poetry run pfrules "How does grappling work?"  # Ask a rules question
poetry run pfrules --lookup "How does grappling work?"  # Matching sections with snippets, no LLM
poetry run pfrules --cite "Can I cast a spell while grappled?"  # Judge's research as verbatim quotes, no ruling
poetry run pfrules --build "a PC who specializes in sniping"    # Character builder: cited option survey plus builds
poetry run pfrules-vectordb --build            # Build search index
poetry run pfrules-preprocess -v               # Process markdown to manifests
poetry run pfrules-db stats                    # Database statistics
poetry run pfrules-bench                       # Compare rerankers on hard queries
poetry run pfrules-answer-bench --limit 5       # Grade the judge's rulings against accepted answers
poetry run pfrules-answer-bench --mode cite      # Grade cite mode's quotes: reconstructable, ordered, bolded
poetry run pfrules-builder-bench                 # Options-index recall on the builder goals (no LLM)
poetry run pfrules-builder-bench --mode build    # The builder's surveys and builds, graded mechanically
poetry run pfrules-server                      # Start web server
```

See `cli/CLAUDE.md` for full command documentation.

## Web Frontend

```bash
# Install frontend dependencies (one-time)
npm --prefix frontend install

# Build frontend (requires Node.js)
npm run build

# Start server (serves frontend at http://localhost:8000)
poetry run pfrules-server
```

Root `package.json` provides convenience scripts (`build`, `dev`, `type-check`, `lint`, `preview`) that delegate to `frontend/`. See `frontend/CLAUDE.md` for frontend development details.

## Key Components

**Scraping Pipeline** - Scripts in `scraper/` discover URLs, fetch HTML, and convert to markdown. See `scraper/CLAUDE.md`.

**Preprocessing** - LLM-powered section extraction from markdown into manifests. Spells, feats, items, magic weapon and armor special abilities, named magic items (specific weapons, armor and shields, rings, rods, staves; artifacts and relics are left out as adventure spoilers), monster statblocks, character traits and class feature options (domains, mysteries, talents, schools...) are indexed title-only without an LLM, so only a question that uses the name reaches them; bestiary templates and the 20 dragon kinds (green dragon, gold dragon...) are indexed whole-page without an LLM but embedded. See `src/pfruleslawyer/preprocessing/CLAUDE.md` and `config/CLAUDE.md`.

**Benchmarks** - `config/ranking_benchmark.yaml` holds retrieval cases for `pfrules-bench`. `config/community_questions.yaml` holds 76 hard PF1e questions from the Paizo FAQ, rpg.stackexchange and r/Pathfinder_RPG with accepted answers; `pfrules-answer-bench` asks them and grades the rulings with a second model call. `config/tricky_questions.yaml` holds table questions whose answers are not yet known. `config/builder_benchmark.yaml` holds 20 character goals with the options a survey must name, for `pfrules-builder-bench`. See `config/CLAUDE.md`.

**Content coverage** - `docs/content-coverage-audit.md` lists which parts of d20pfsrd are indexed, which first-party areas are still missing (afflictions, cursed items, ARG racial archetypes...), and which were left out on purpose (optional subsystems, third-party content). Occult Adventures is included; Mythic is not.

**Vector Search** - Semantic search over rules using ChromaDB embeddings. See `src/pfruleslawyer/search/CLAUDE.md`.

**RAG Q&A** - Retrieval-augmented generation for answering rules questions. After a ruling, the user can ask follow-up questions in the same conversation; the server is stateless and the client passes the conversation back. See `src/pfruleslawyer/rag/CLAUDE.md`.

**Lookup mode** - The same search without the judge: the ranked sections come back directly, each with the passage most relevant to the question, for users who want a fast link to the rules and will make the ruling themselves. `pfrules --lookup` and `POST /api/lookup`; the web UI does not offer it for now (removed 2026-10-24, it added little over cite mode). An optional extractive tier has Claude Haiku pick verbatim quotes, verified against the text (`--extract`, `extractive`, "Quote with Haiku"). See `src/pfruleslawyer/search/CLAUDE.md` (snippet selection) and `src/pfruleslawyer/rag/CLAUDE.md`.

**Builder mode** - A character goal in plain words ("a PC who specializes in sniping") goes to a model that browses a second index, `pf_options`: about 16,400 feats, spells, archetypes, traits, races and racial traits, class features, class options and items, embedded by their effect text with bge-large and filterable by kind, class, level, race and price. The rules index stays title-only for options. The model decomposes the goal into mechanics, searches per mechanic and kind, reads every option it will name, and answers with a survey grouped by kind (each option cited `[Sn]`) plus up to three builds to level 12 as JSON. Each build's feats are checked against the prerequisite graph, BAB, level and skill ranks. Follow-ups revise the builds. `pfrules --build`, `POST /api/build`, and the Build position of the web UI's mode switch. Traits (1,328 pages) were indexed for it. See `src/pfruleslawyer/rag/CLAUDE.md`, "Builder mode", `src/pfruleslawyer/search/CLAUDE.md`, "Options index", and `docs/character-builder-plan.md`.

**Cite mode** - Between lookup and a ruling: the judge runs its full research loop (follow-up searches, link following, follow-up questions) but returns verified verbatim quotations grouped by section, each with a short label and a deep link, instead of a ruling. Lookup mode fails on questions whose answer is spread over several rules or turns on a term the top results only reference; cite mode fixes that at the judge's cost (8-13s, $0.02-0.06 with Sonnet). `pfrules --cite`, `POST /api/cite`, and the Cite position of the Ruling/Cite switch in the web UI. See `src/pfruleslawyer/rag/CLAUDE.md`, "Cite mode".

## Module Documentation

Each directory contains its own CLAUDE.md with detailed documentation:

| Directory | Description |
|-----------|-------------|
| `src/pfruleslawyer/` | Main Python package |
| `src/pfruleslawyer/core/` | Domain models (Section, HtmlCacheDB) |
| `src/pfruleslawyer/extraction/` | SectionExtractor for loading sections |
| `src/pfruleslawyer/modification/` | Markdown modification before preprocessing |
| `src/pfruleslawyer/preprocessing/` | LLM processing modes and functions |
| `src/pfruleslawyer/search/` | Vector store, lemmatizer, reranker |
| `src/pfruleslawyer/rag/` | Q&A logic with tool use |
| `src/pfruleslawyer/web/` | FastAPI server and SSE streaming |
| `frontend/` | React SPA frontend |
| `cli/` | CLI entry points and commands |
| `config/` | Configuration file formats |
| `data/` | Generated manifests and vector index |
| `scraper/` | HTML scraping pipeline |
| `tests/` | Test suite structure |
| `tools/` | Standalone utility scripts |

## Testing

```bash
poetry run pytest                    # All tests
poetry run pytest tests/unit/        # Fast unit tests
poetry run pytest tests/integration/ # Tests requiring index
```

See `tests/CLAUDE.md` for test organization details.

## Environment

Requires `ANTHROPIC_API_KEY` in `.env` file. `pfrules-server` uses `PFRULES_SERVER_ANTHROPIC_API_KEY` instead when set, so the friends' web app and local testing bill to separate keys. The default `jev` reranker needs `TYPESAFE_API_KEY`; without it, searches fall back to the local `ms-marco` cross-encoder.

**Shared deployment.** The web server can sit behind Cloudflare Tunnel plus Cloudflare Access so only an allowlist of friends reaches it. `PFRULES_ACCESS_TEAM_DOMAIN` and `PFRULES_ACCESS_AUD` turn on token verification in the app itself; `PFRULES_ALLOWED_MODELS`, `PFRULES_RATE_PER_MINUTE`/`_HOUR`, `PFRULES_DAILY_BUDGET_USD` and friends cap what a request may cost; every request is logged to `data/usage.db` (`pfrules-server --usage`). All of it is off when unset. See `docs/deployment-plan.md`, `deploy/README.md` and `src/pfruleslawyer/web/CLAUDE.md`.
