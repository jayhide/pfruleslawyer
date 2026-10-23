# CLI Module

Command-line interface entry points.

## Files

- `ask.py` - Rules Q&A CLI (`pfrules`)
- `server.py` - API server (`pfrules-server`)
- `vectordb.py` - Vector store management (`pfrules-vectordb`)
- `preprocess.py` - Preprocessing CLI (`pfrules-preprocess`)
- `db.py` - Database queries (`pfrules-db`)
- `benchmark.py` - Ranking benchmark over hard queries (`pfrules-bench`)

## Commands

### pfrules
Ask rules questions:
```bash
poetry run pfrules "How does grappling work?"
poetry run pfrules -v                    # verbose
poetry run pfrules --timing              # show timing breakdown
poetry run pfrules --no-rerank           # disable reranking
poetry run pfrules --reranker jev        # reranker: ms-marco (default), bge-large, llm-haiku, jev
poetry run pfrules --no-tools            # no follow-up searches
poetry run pfrules                       # interactive mode
poetry run pfrules --lookup "Can I 5-foot step while grappled?"  # matching sections with snippets, no LLM
poetry run pfrules --lookup              # interactive lookup
poetry run pfrules --lookup --extract "..."  # Claude Haiku picks verbatim quotes for the top results
poetry run pfrules --cite "Can I cast a spell while grappled?"  # the judge's research as verified quotations, no ruling
poetry run pfrules --cite                # interactive cite mode with follow-ups
```

Interactive mode keeps a conversation: after a ruling, the prompt becomes `Follow-up:` and the next question is answered in context (the lawyer keeps its sources and searches for more as needed). Type `new` to start a fresh conversation.

`--lookup` skips the judge: it prints the ranked sections with their d20pfsrd links and, for the results near the top score, the passage most relevant to the question (see `src/pfruleslawyer/rag/CLAUDE.md`, "Lookup mode"). `-n`, `--no-rerank` and `--reranker` apply; `--model` and `--no-tools` do not. `-v` or `--timing` prints the search and snippet times. `--extract` adds one Claude Haiku call that replaces the primary results' snippets with verbatim quotes (verified against the rules text; about 1s, needs `ANTHROPIC_API_KEY`); quoted snippets print under a `quoted:` line.

`--cite` runs the full judge loop (initial search plus the model's own `search_rules`/`follow_link` calls) but returns verbatim quotations instead of a ruling (see `src/pfruleslawyer/rag/CLAUDE.md`, "Cite mode"). Each quote is verified against the section text and dropped if it is not verbatim; the output lists sections in order of relevance, each quote under a short label of what it covers, with a deep link to the sub-heading it sits under. `--model` (`sonnet`, `opus`, `haiku`), `-n`, `--no-tools`, `--reranker` and `--timing` apply. Without a question it runs a REPL where further questions are follow-ups in the same conversation (`new` starts over). About 8-13s and $0.02-0.06 with Sonnet.

The answer cites rules inline as `[S2]` markers and is followed by a `Sources cited:` list with a d20pfsrd.com link per cited section (see `src/pfruleslawyer/rag/CLAUDE.md`).

### pfrules-vectordb
Manage the vector search index:
```bash
poetry run pfrules-vectordb --build      # build/rebuild index
poetry run pfrules-vectordb --rebuild-indices  # rebuild lemmatized indices only (after lemmatizer changes)
poetry run pfrules-vectordb -q "grapple" # query
poetry run pfrules-vectordb -q "grapple" --reranker jev  # query with a specific reranker
poetry run pfrules-vectordb              # show stats
```

### pfrules-preprocess
Process markdown into manifests:
```bash
poetry run pfrules-preprocess --stats    # show what would be processed; warns about config URLs that match no cached page
poetry run pfrules-preprocess --dry-run  # preview without API calls
poetry run pfrules-preprocess -v         # process all
poetry run pfrules-preprocess --category "Spells"  # specific category
poetry run pfrules-preprocess --force --url URL [--url URL ...]  # re-extract specific pages
poetry run pfrules-preprocess --split-oversized --dry-run -v  # preview splitting of chapter-scale sections
poetry run pfrules-preprocess --split-oversized               # split them (LLM writes child metadata), then rebuild the index

# Markdown modification commands
poetry run pfrules-preprocess --list-modifications           # list configured modifications
poetry run pfrules-preprocess --preview-modifications URL    # preview changes for a URL
```

### pfrules-server
Run the FastAPI web server:
```bash
poetry run pfrules-server                # start on localhost:8000
poetry run pfrules-server --port 8080    # custom port
poetry run pfrules-server --host 0.0.0.0 # bind to all interfaces
poetry run pfrules-server --reload       # development mode with auto-reload
poetry run pfrules-server --workers 4    # multiple workers
```

### pfrules-bench
Compare rerankers on the hard-query cases in `config/ranking_benchmark.yaml`:
```bash
poetry run pfrules-bench                          # none, ms-marco, jev
poetry run pfrules-bench --rankers ms-marco jev -v  # chosen rankers, show top results
poetry run pfrules-bench --case shield-other      # one case
poetry run pfrules-bench --save before.json       # keep a run
poetry run pfrules-bench --compare before.json    # pass/fail changes since that run
```
Each case lists sections that must rank within `top` and tempting false positives that must rank below them. The summary gives cases passed, mean reciprocal rank of the first expected section, and average seconds per query. Add a case whenever a ranking failure is found.

### pfrules-db
Query the HTML cache database:
```bash
poetry run pfrules-db stats              # database statistics
poetry run pfrules-db get URL            # get markdown for URL
poetry run pfrules-db list               # list all URLs
poetry run pfrules-db search 'feats/%'   # search URLs
```
