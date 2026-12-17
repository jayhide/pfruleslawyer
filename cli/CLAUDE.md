# CLI Module

Command-line interface entry points.

## Files

- `ask.py` - Rules Q&A CLI (`pfrules`)
- `server.py` - API server (`pfrules-server`)
- `vectordb.py` - Vector store management (`pfrules-vectordb`)
- `preprocess.py` - Preprocessing CLI (`pfrules-preprocess`)
- `db.py` - Database queries (`pfrules-db`)
- `benchmark.py` - Ranking benchmark over hard queries (`pfrules-bench`)
- `answer_benchmark.py` - Answer benchmark: the judge's rulings graded against accepted answers (`pfrules-answer-bench`)
- `builder_benchmark.py` - Character-builder benchmark: options-index recall and the builder's surveys and builds, graded mechanically (`pfrules-builder-bench`)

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
poetry run pfrules --build "a PC who specializes in sniping"  # character builder: option survey plus builds
poetry run pfrules --build --level 8 "a halfling grappler"     # builds to level 8
poetry run pfrules --build               # interactive builder: follow-ups revise the builds
```

Interactive mode keeps a conversation: after a ruling, the prompt becomes `Follow-up:` and the next question is answered in context (the lawyer keeps its sources and searches for more as needed). Type `new` to start a fresh conversation.

`--lookup` skips the judge: it prints the ranked sections with their d20pfsrd links and, for the results near the top score, the passage most relevant to the question (see `src/pfruleslawyer/rag/CLAUDE.md`, "Lookup mode"). `-n`, `--no-rerank` and `--reranker` apply; `--model` and `--no-tools` do not. `-v` or `--timing` prints the search and snippet times. `--extract` adds one Claude Haiku call that replaces the primary results' snippets with verbatim quotes (verified against the rules text; about 1s, needs `ANTHROPIC_API_KEY`); quoted snippets print under a `quoted:` line.

`--cite` runs the full judge loop (initial search plus the model's own `search_rules`/`follow_link` calls) but returns verbatim quotations instead of a ruling (see `src/pfruleslawyer/rag/CLAUDE.md`, "Cite mode"). Each quote is verified against the section text and dropped if it is not verbatim; the output lists sections in order of relevance, each quote under a short label of what it covers, with a deep link to the sub-heading it sits under. `--model` (`sonnet`, `opus`, `haiku`), `-n`, `--no-tools`, `--reranker` and `--timing` apply. Without a question it runs a REPL where further questions are follow-ups in the same conversation (`new` starts over). About 8-13s and $0.02-0.06 with Sonnet.

`--build` runs the character builder (see `src/pfruleslawyer/rag/CLAUDE.md`, "Builder mode"): the model searches the options index by effect, reads every option it names, and prints a survey of options by kind with `[Sn]` citations, then up to three builds as level tables, each followed by the mechanical prerequisite check's findings (`! level 7: Master Sniper needs Rapid Shot first`), then the cited sources. `--model`, `--level`, `-v` and `--timing` apply. Without a goal it runs a REPL where further messages revise the answer ("make it a halfling", "take it to 20"). About 60-130s and $0.20-0.45 per goal with Sonnet (mean 85s and $0.30 on the builder benchmark).

The answer cites rules inline as `[S2]` markers and is followed by a `Sources cited:` list with a d20pfsrd.com link per cited section (see `src/pfruleslawyer/rag/CLAUDE.md`).

### pfrules-vectordb
Manage the vector search index:
```bash
poetry run pfrules-vectordb --build      # build/rebuild index
poetry run pfrules-vectordb --rebuild-indices  # rebuild lemmatized indices only (after lemmatizer changes)
poetry run pfrules-vectordb --build-options    # rebuild only the character options index (--build does both)
poetry run pfrules-vectordb --rebuild-option-records  # rewrite options.json (row summaries, prerequisites, feat graph) without re-embedding, ~6s
poetry run pfrules-vectordb --options "reduce the stealth penalty for sniping" --kind feat --class slayer --max-level 6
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
poetry run pfrules-server --workers 4    # multiple workers (the store is loaded per process; use 1 on a shared box)
poetry run pfrules-server --usage        # print the usage log for the last 7 days, by user and mode, and exit
poetry run pfrules-server --usage 30     # last 30 days
```

When `PFRULES_SERVER_ANTHROPIC_API_KEY` is set, the server copies it into `ANTHROPIC_API_KEY` for its own process before anything else runs, so friends' queries bill to the server's key and every other command keeps the local one. At startup it prints which key it uses, whether Cloudflare Access verification is on, the models offered and the rate limits and daily budget (all from the environment, see `src/pfruleslawyer/web/CLAUDE.md`, "Authentication and guardrails"), warns when binding to a non-localhost address with verification off, and exits with code 2 when `PFRULES_ALLOWED_MODELS` names an unknown model. `deploy/` holds the systemd unit, an example `.env` and the setup checklist.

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

### pfrules-answer-bench
Ask the judge the community questions in `config/community_questions.yaml` and grade each ruling against the accepted answer with a second model call:
```bash
poetry run pfrules-answer-bench                      # all 76 questions, Sonnet judge and grader
poetry run pfrules-answer-bench --limit 5 --workers 3  # quick run, three questions at a time
poetry run pfrules-answer-bench --topic combat --no-faq  # rules-text combat questions only
poetry run pfrules-answer-bench --id trip-lock-standing-up -v  # one question, show the judge's searches
poetry run pfrules-answer-bench --model haiku --save haiku.json
poetry run pfrules-answer-bench --save after.json --compare before.json  # verdict changes since a run
poetry run pfrules-answer-bench --regrade baseline.json --id some-question  # re-grade saved rulings only
poetry run pfrules-answer-bench --mode cite --workers 4 --save bench/cite.json  # grade cite mode's quotes instead of rulings
```
The grader returns `correct` (reaches the reference's main conclusion, contradicts nothing), `partial` (main conclusion right but a secondary point missed or contradicted, or hedging between answers) or `wrong`, with a one-line reason printed under every non-correct question. The score counts correct as 1 and partial as 0.5. The summary splits FAQ-backed questions (whose accepted answer rests on a Paizo FAQ; the FAQs are indexed, so a miss there is usually a retrieval failure) from rules-text questions, then by topic, and totals judge time and cost. `--save` writes the report, with every ruling, after each question so an interrupted run keeps what it did. `--workers` runs questions concurrently through one shared store and client. `--regrade report.json` re-grades the rulings saved in a report without asking the judge again, for a changed grader, grader prompt or reference answer (combine with `--id` to re-grade a few). A full Sonnet run is roughly 76 x 15-30s of judge time and $3-6. Judge options (`--model`, `-n`, `--reranker`, `--no-rerank`, `--no-tools`) are those of `pfrules`.

`--mode cite` runs `cite_rules()` instead of the judge and grades the citations with `CITE_GRADER_SYSTEM`: the quotes are rendered in order with their section, label and `**key**` phrase (`render_citations()`), and the grader is asked whether a careful reader could reach the reference's main conclusion from the quotes alone (`correct`/`partial`/`wrong`, same scoring), whether the quote that decides the question is first (`ordering` good/poor) and whether the bold spans mark the decisive words (`emphasis` good/poor/none; `none` is forced when nothing is bolded). It also returns `missing`, the rules a reader would still need, printed under non-correct questions. The summary adds ordering and emphasis tallies, quotes per question and quotes dropped as not verbatim. The saved report keeps the rendered text as `ruling` (so `--regrade --mode cite` works) plus the structured `citations`, `missing`, `dropped`, `unparsed` and the titles of every section read (`sources`). A report records its `mode`; `--regrade` refuses a report from the other mode.

### pfrules-builder-bench
Measure the character builder on the goals in `config/builder_benchmark.yaml`:
```bash
poetry run pfrules-builder-bench --check                # every expected title is an indexed option
poetry run pfrules-builder-bench                        # recall mode: raw options-index recall, no LLM (seconds)
poetry run pfrules-builder-bench --mode build --workers 5 --save bench/builder.json  # the builder itself (~$6, ~7 min with 5 workers)
poetry run pfrules-builder-bench --mode build --id sniper -v  # one goal, print the answer
```
`recall` runs `OptionsIndex.search()` with the goal as one query (top 40) and again once per option kind (top `SEARCH_DEFAULT_N`, 30, each: what one `search_options` call shows the builder) and reports how many `expect` titles each reached, plus any `avoid` title in the single query's top 40. It measures the embedder and the facets; the builder decomposes the goal into mechanics first, so its own recall is higher. `build` runs `build_character()` per goal and grades it without a model call: survey recall is the share of `expect` titles among the sources the answer cites, `avoid` titles cited are listed, and each proposed build goes through `check_build_legality()`. The summary gives total recall, builds proposed, illegal feat placements, cost and mean seconds per goal; `--save` keeps every answer, its parsed builds and the titles of everything read.

### pfrules-db
Query the HTML cache database:
```bash
poetry run pfrules-db stats              # database statistics
poetry run pfrules-db get URL            # get markdown for URL
poetry run pfrules-db list               # list all URLs
poetry run pfrules-db search 'feats/%'   # search URLs
```
