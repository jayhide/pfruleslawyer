# PF Rules Lawyer

A Pathfinder 1st Edition rules assistant. It searches rules text scraped from [d20pfsrd.com](https://www.d20pfsrd.com/), has Claude read the relevant sections, and answers with links to the rules it relied on.

![A ruling in the web UI, with numbered citations linking to the rules sections](docs/images/ui-ruling.png)

## What it does

| Mode | What you get | Where |
|------|--------------|-------|
| **Ruling** | An answer to a rules question, with numbered citations | Web UI, `pfrules` |
| **Cite** | The same research, returned as verbatim quotes checked against the rules text, with no ruling | Web UI, `pfrules --cite` |
| **Build** | Feats, archetypes, traits, spells and items that serve a character goal, plus proposed builds checked against feat prerequisites | Web UI, `pfrules --build` |
| **Lookup** | Matching rules sections with the most relevant passage, with no LLM call by default | `pfrules --lookup` |

In the first three modes Claude can run its own follow-up searches and follow links in the rules text, and you can ask follow-up questions in the same conversation.

![A proposed build in the web UI, with feats and class features by level](docs/images/ui-build.png)

The rules index holds about 22,000 sections: core rules, classes, feats, spells, items, monsters and the Paizo FAQ. Build mode uses a second index of about 16,400 character options, searchable by what they do. Coverage is first-party content only. [docs/content-coverage-audit.md](docs/content-coverage-audit.md) lists what is missing or left out on purpose.

## Setup

You need Python 3.10+, [Poetry](https://python-poetry.org/), and Node.js 18+ for the web UI.

```bash
poetry install
poetry run python -m spacy download en_core_web_sm
```

Create a `.env` file in the project root:

```bash
ANTHROPIC_API_KEY=...   # required for everything except lookup and index queries
TYPESAFE_API_KEY=...    # optional: the default Jev reranker; without it, a local ms-marco model is used
```

### Build the search index

The scraped pages and the search index are not in the repository. The section manifests are, so a fresh clone doesn't need to run the LLM preprocessing step.

```bash
cd scraper                                 # these two scripts use paths relative to this directory
poetry run python scrape_html.py           # download about 24,700 pages; takes hours
poetry run python convert_to_markdown.py   # convert them to markdown
cd ..
poetry run pfrules-vectordb --build        # build the rules and character options indexes
```

## Usage

### Web UI

```bash
npm --prefix frontend install   # first time only
npm run build
poetry run pfrules-server       # http://localhost:8000
```

To share the server with other people, see [deploy/README.md](deploy/README.md). It covers sign-in through Cloudflare Access, rate limits and a daily budget.

### Command line

```bash
poetry run pfrules "How does grappling work?"
poetry run pfrules --cite "Can I cast a spell while grappled?"
poetry run pfrules --build "a PC who specializes in sniping"
poetry run pfrules --lookup "How does grappling work?"
poetry run pfrules              # interactive, with follow-up questions
```

With the default Sonnet model, a cite question costs about $0.02-0.06 and a build about $0.20-0.45.

## Development

```bash
poetry run pytest tests/unit/          # fast tests
poetry run pytest                      # all tests (needs the search index)
npm run type-check && npm run lint     # frontend checks
poetry run pfrules-bench               # retrieval ranking benchmark
poetry run pfrules-answer-bench --limit 5   # grade rulings against accepted answers (makes paid API calls)
```

| Directory | Contents |
|-----------|----------|
| `src/pfruleslawyer/` | Main package: search, question answering, web API |
| `frontend/` | React web UI |
| `cli/` | Command-line entry points |
| `scraper/` | Scraping and markdown conversion |
| `config/` | Preprocessing config and benchmark cases |
| `data/` | Section manifests and generated indexes |
| `deploy/` | Files and checklist for hosting the server |
| `docs/` | Design notes and plans |

Most directories have a `CLAUDE.md` with detailed documentation. Start with the [root one](CLAUDE.md), or [cli/CLAUDE.md](cli/CLAUDE.md) for every command and option.

## AI disclosure

This project is developed with [Claude Code](https://claude.com/claude-code), Anthropic's AI coding agent, which is used to write code, tests and documentation, including this README. Commits made with it carry a `Co-Authored-By: Claude` line.

## License

Private/Internal Use
