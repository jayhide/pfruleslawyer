# Character-builder assistant: implementation plan

Written 2026-10-27. Status: built the same day, steps 1-7 (section 6 records what was built and measured, and the review of the search path that followed); step 8 open.

The idea: Pathfinder 1e has more character options than anyone can browse by
hand (the index alone holds 3,279 feats, 2,686 spells, 1,283 archetypes, 1,668
wondrous items and some 2,000 class-option pages). A builder assistant takes a
goal in plain words ("a PC that specializes in sniping", "a melee cleric who
never casts in combat", "something that makes Intimidate matter") and does the
browsing: it finds every race, trait, class, archetype, class option, feat,
spell, skill trick and item that bears on the goal, explains how they fit
together, and proposes one or more builds with a level-by-level plan.

The rules lawyer already has most of the backbone: the scraped corpus, the
section index, the search pipeline, the judge's research loop with tools, the
web server with modes, and a benchmark harness. This plan says what carries
over as-is, what has to change, and in what order to build it.

## 1. Why the current search cannot do this on its own

The rules lawyer's retrieval is tuned for **rules questions**, where the user
names the thing they are asking about. For that purpose every option category
(feats, spells, archetypes, talents, items, monsters: 15,600 sections, 47 MB of
text) is indexed **title-only**: no embeddings, reached only when the query
contains the option's name. That was the right call for rulings. A question
about falling must not surface the Ring of Feather Falling, and a question
about sneak attack must not drown in the 70 rogue archetypes.

A builder question is the opposite shape. The user does not know the names;
finding the names is the job. Measured on 2026-10-27 with lookup mode:

```
pfrules --lookup "options that improve sniping: attacking from stealth at range and staying hidden"
```

returned three results, all literal title matches: the Stealth skill's Sniping
sub-heading and the two "Sniping" weapon special abilities. The index at that
moment held **21 sections with "snip" in the title** (Expert Sniper, Master
Sniper, Sniper Shot, the Sniper rogue archetype, the Woodland Sniper and Wyrm
Sniper archetypes, the Stealthy Sniper, Sniper's Eye and Superior Sniper rogue
talents, Sniper Goggles, the Skulking Sniper's Blowgun, Improved and Greater
Sniping) and **13 more that only mention sniping in the body** (the Commando,
Crossbowman, Guerrilla and Far Strike Monk archetypes, the Ambushing weapon
property, the halfling Swift as Shadows trait, the Silent Sentry Crossbow).
None of them was reachable, because none of the query's words matched a title
and none of these sections is embedded. And this is the easy case, where the
goal word is in the option names. "A PC who disables enemies from range"
would find nothing by title at all.

So the builder needs a second retrieval path over the same sections: **search
options by what they do**, with filters on what kind of option they are and
who can take them. It must not replace the rules lawyer's path, which the
ruling modes keep.

## 2. What carries over unchanged

- **Corpus and sections.** `data/vectordb/sections.json` already holds every
  option as one section with title, source page, category and full text. The
  builder reads the same file; no re-scrape, no re-preprocess for what is
  already indexed.
- **The research loop.** `answer_rules_question()` is a system prompt, an
  initial search, a tool loop (`search_rules`, `follow_link`, budget of 5), a
  `SourceRegistry` numbering every delivered section, `[Sn]` citations, and
  follow-ups via a client-held `Conversation`. Cite mode showed the loop takes
  a different system prompt and a different output contract without changes
  to the loop itself. The builder is a third such mode with its own prompt,
  its own tools and a larger tool budget.
- **Citations and deep links.** Every option the assistant names should link
  to its d20pfsrd page exactly as rulings do (`source_from_result`). A build
  proposal that cannot be checked against the text is worth little.
- **Web plumbing.** `/api/cite` is the template for a new endpoint: request
  model, SSE streaming, auth, model allowlist, rate limits, daily budget and
  the usage log all apply as they are.
- **Benchmark harness.** `pfrules-answer-bench` asks a YAML of questions and
  grades answers with a second model call. The builder gets its own YAML and
  its own grading rubric, but the runner, cost reporting and `bench/` output
  are reused.

## 3. What has to be built

### 3.1 An options index (the core of the work)

A second ChromaDB collection, `options`, holding one document per character
option, embedded by its **effect text**, with metadata facets for filtering.
It lives next to the existing `passages` collection in the same `chroma.sqlite3`
and is built by the same `pfrules-vectordb --build` (or a `--build-options`
flag so the rules index is not rebuilt for it).

**What goes in.** Every section in an option category: Feats, Spells,
Archetypes, Races, Alternate Racial Traits, Weapons, Wondrous Items, Specific
Magic Weapons and Armor, Rings, Rods, Staves, Weapon and Armor Special
Abilities, and every class-option category (Rogue Talents, Rage Powers, Cleric
Domains, Arcane Schools, Oracle Mysteries, Bloodlines, Hexes, Discoveries,
Arcana, Exploits, Masterpieces, Tricks, Inquisitions, Orders, Spirits...).
Plus the per-feature sections of the `Classes` category ("Sneak Attack
(Rogue)", "Favored Enemy (Ranger)"), which are what tells the assistant which
class delivers a mechanic. Monsters, Templates, Dragons, Core Rules, Skills
rules and FAQ stay out: they are not things a PC picks. About 14,000
documents, 25 MB of text.

**What is embedded.** Not the whole page. For a feat, the Benefit paragraph
(and Special); for a spell, the DESCRIPTION block without the stat lines; for
an archetype, its lead paragraph plus the first sentence of each altered
feature; for an item, the DESCRIPTION block. The stat lines (school, level,
components, price, aura, prerequisites) are noise for a "what does it do"
embedding but are exactly the facets. The default embedder (`all-MiniLM-L6-v2`,
256-token cap) is enough for a feat's Benefit; long archetypes and spells are
split with the existing `split_into_passages()` and collapsed to the parent at
query time, as the rules index already does. Embedding 14,000 documents
locally takes minutes, not money.

**Facets** (ChromaDB `where` filters), parsed deterministically from the text
d20pfsrd already structures:

| Facet | Source | Used for |
|---|---|---|
| `kind` | category (feat, spell, archetype, trait, item, class_feature, race...) | "show me feats only" |
| `subkind` | feats: folder in the URL (combat, general, racial, teamwork, metamagic, story...); items: slot or type | "combat feats" (fighter bonus feats), slot planning |
| `classes` | spells: the `**Level**` line (2,678 of 2,686 spells have it); archetypes: the class folder of the URL; class options: the category; class features: the "(Rogue)" suffix | "what can a slayer take", spell lists per class |
| `level` | spells: per-class level from the same line; class features: the level named in the text when present | "available by level 5" |
| `prerequisites_text` | feats: the `**Prerequisites**` line (3,028 of 3,279 feats have one); talents, discoveries: "A rogue must be at least 10th level" sentences | shown to the model, and a `min_level`/`min_bab` facet where a number can be parsed |
| `race` | racial feats and alternate racial traits: the race named in the prerequisite or title | "options for a halfling" |
| `price_gp` | items: the Price line | wealth-by-level budgeting |
| `source_book` | the Section 15 product line already read by `first_party_only` | let the user say "Core and APG only" |

Parsing is the usual d20pfsrd regex work. The rule from the rest of the
project applies: a facet that cannot be parsed is left empty, never guessed.
The LLM can read the prerequisite line itself when the facet is missing.

**Prerequisite graph.** Feats name their prerequisites by name ("Point-Blank
Shot, Precise Shot, base attack bonus +6"). Resolving those names against the
title index gives a `requires` edge list for feats and a `required_by` reverse
list, which lets the assistant walk a chain (Precise Shot leads to Improved
Precise Shot leads to Pinpoint Targeting) and lets a build plan check that
each feat's prerequisites are met at the level it is taken. The feat
prerequisite lines are regular enough that this should resolve for most of
them; unresolved names stay as text.

### 3.2 The assistant's tools

The builder loop gets tools that fit browsing rather than ruling. Suggested
set, each a thin wrapper over the options collection or the existing store:

- `search_options(query, kind?, classes?, max_level?, race?, n)`: semantic
  search over effect text with facet filters. Returns compact rows (title,
  kind, one-line effect, prerequisites, source, link), **not** full sections.
  Twenty rows of 150 characters are cheaper than one archetype page, and
  browsing is about breadth. Default `n` of 15, cap 40.
- `get_option(name)`: the full text of one option by exact title, through the
  existing title index. The model calls this before it commits an option to
  a build so the proposal rests on the actual text.
- `feat_chain(name)`: the prerequisite tree above and below a feat, from the
  graph in 3.1.
- `search_rules(query)`: the rules lawyer's existing search, for the mechanic
  behind an option (how sneak attack range works, what the sniping penalty
  is). Same tool, same store.
- `follow_link(url)`: unchanged.

Tool budget: rulings use 5 calls. A build needs more browsing; start at 15
and measure. Prompt caching matters here more than for rulings because the
history grows with every browse result; the pinned `anthropic<1.0` SDK is the
blocker noted in `rag/CLAUDE.md`, and this is the mode that justifies the
upgrade.

### 3.3 The builder prompt and output contract

A new system prompt (`rag/builder.py`, next to `cite.py`) with these jobs:

1. **Decompose the goal into mechanics** before searching. "Sniping" is:
   ranged attacks from Stealth, the -20 sniping penalty, ranged sneak attack
   range (30 ft), precision damage at range, initiative and surprise rounds,
   concealment, movement after attacking. The decomposition drives the
   searches; without it the model searches for the goal word and stops, which
   is exactly the failure the lookup baseline shows.
2. **Browse per mechanic and per kind.** One `search_options` per mechanic,
   then filtered passes by kind for anything the first pass under-covered.
3. **Shortlist and verify.** `get_option` on everything that will appear in
   the answer. The prompt forbids naming a prerequisite, level or bonus that
   was not read from the text.
4. **Answer in two parts.** First, a survey: options grouped by kind (race,
   traits, class and archetype, class options, feats in chain order, spells,
   items), one line each on what it contributes to the goal, each cited
   `[Sn]`. Second, zero to three proposed builds: race, class/archetype,
   feats by level 1 to 12 (or to the level the user asked for), key class
   choices, early items, and a sentence on the trade-off each build makes.
   Prerequisite chains must be satisfiable in the order given.
5. **Follow-ups** reuse the conversation: "make it a halfling", "no Occult
   Adventures", "take it to 20", "swap the rogue for a slayer".

Rulings and cite mode return structured citations; the builder's output is
prose plus a structured `builds` block (JSON in the final message, parsed the
way `parse_citations()` parses cite output) so the web UI can render a build
as a table and so the benchmark can check it mechanically.

### 3.4 Where the user meets it

- **CLI:** `pfrules --build "a PC that specializes in sniping"`, with the same
  REPL follow-up behaviour as rulings. This is the first thing to ship; it
  exercises everything below the UI.
- **Web:** `POST /api/build` streaming like `/api/ask`, and a fourth position
  on the mode switch (or a separate page: the builder's answer is long and
  wants a different layout, with the survey as collapsible groups and each
  build as a level table). The frontend work is real but comes last.

### 3.5 Content the builder needs that the index lacks

From `docs/content-coverage-audit.md`, the open gaps that matter to a builder
specifically. These are config entries, not new code, and 3.1 picks them up
automatically once they are indexed:

| Area | Why the builder needs it | Pages | Effort |
|---|---|---|---|
| **Traits** (and drawbacks) | Two traits are part of every PF1e character; combat and regional traits are where "+1 to a thing" lives. 1,460 pages are cached. | ~1,460 | One title-only entry with `first_party_only`; trait type from the URL folder as a facet |
| ARG racial archetypes | Race-specific archetypes under the core race pages | 27 | Config entry |
| "More races" (android, kasatha, ghoran, wyrwood...) | Race choice | 53 | `race` mode entry; check first-party |
| Character advancement | Feat levels, multiclassing, favored class bonus rules | 1 | `full` entry |
| Equipment: goods, alchemical items, firearms, armor subpages | Mundane gear and alchemical items are part of low-level builds; firearms for gunslinger builds | ~95 | `full` entries; some cleanup |
| Spell lists by class | Which spells a class gets is already in each spell's Level line, so this is lower priority than it looks | 24 | Skip at first |
| Retraining | Follow-ups like "can I retrain into this" | 2 | Config entry |

Traits are the one that cannot wait; a builder that proposes no traits is
visibly incomplete. The rest can follow the first measurement.

The chained barbarian, monk, rogue and summoner remain out, per the
2026-10-23 decision. A builder user who asks for a chained rogue is told the
unchained one is what the index knows.

### 3.6 Benchmark

Write `config/builder_benchmark.yaml` before tuning anything, in keeping with
the project's rule that criteria are tested on unseen cases rather than the
case that motivated them. Two kinds of case:

- **Recall cases**: a goal plus a hand-made list of options that any
  competent survey must name, with a few that must not appear (a "sniping"
  survey that lists the Sniper Cactus has a problem). Graded mechanically
  from the cited sources, no LLM grader needed. Twenty goals across archetype
  families (sniper, reach fighter, blaster, debuffer, summoner, skill monkey,
  mounted, unarmed, grappler, face, healer who fights, two-weapon, thrown
  weapons, dirty tricks, intimidate build, gunslinger, animal companion
  focus, a race-first ask, a "fits this party" ask, a flavour-first ask).
- **Legality cases**: a proposed build's feats checked against the
  prerequisite graph and class level table. Mechanical too.

Plus a small set graded by a second model call like `pfrules-answer-bench`:
does the build actually serve the goal, are the trade-offs real. Community
sources (the Paizo forums' build guides, r/Pathfinder_RPG "help me build"
threads with upvoted answers) can seed expected options the same way
`community_questions.yaml` was seeded.

## 4. Order of work

Each step leaves the rules lawyer working as before and is usable on its own.

1. **Options collection and `search_options`** (3.1 without the prerequisite
   graph, and the tool). Build it, then run the sniping query and the other
   nineteen benchmark goals against the raw search to see what recall the
   embedding alone gives. This is the step that decides whether the project
   is worth continuing, and it costs no API money.
2. **Traits** indexed (3.5, first row). Needed for step 1's measurement to
   be honest.
3. **Facets** parsed and filterable; `get_option`.
4. **Builder mode in the CLI** (3.2, 3.3): prompt, tools, output contract,
   follow-ups. Measure cost and latency on the twenty goals; expect several
   times a ruling's cost given the extra browsing.
5. **Benchmark YAML and runner mode** (3.6). Tune the prompt against it.
6. **Prerequisite graph and `feat_chain`**; legality checks in the benchmark.
7. **Web endpoint and UI.**
8. Remaining content from 3.5 as the benchmark shows gaps.

## 5. Open questions and risks

- **Embedding quality on effect text.** `all-MiniLM-L6-v2` is a small model.
  If step 1's recall is poor, the fix is a better local embedder for the
  options collection only (the `bge` family, already a reranker option here)
  rather than a design change; the collection is small enough to re-embed in
  minutes.
- **Breadth versus token cost.** Browsing returns many rows and the model
  reads many options. Compact rows, a hard cap on `n`, and prompt caching are
  the controls; measure before deciding the default model. Haiku may be fine
  for the browsing turns and Sonnet for the final proposal, which the loop
  does not support today (one model per question) and would be a change to
  `answer_rules_question()`.
- **Hallucinated builds.** The model knows a great deal of PF1e from
  pretraining, including options that are third-party, chained-class, or
  misremembered. The `get_option` verification rule and a citation on every
  named option are what keep the output honest; the benchmark's "must not
  appear" lists catch regressions.
- **Optimization advice versus rules text.** Which build is *good* is opinion;
  the rules lawyer prompt forbids opinion unless asked. The builder prompt
  should separate the two: the survey is fact with citations; the proposed
  builds are explicitly the assistant's suggestions, and the trade-off
  sentence says what they give up.
- **Scope of "options".** Prestige classes, cohorts, animal companions,
  eidolons, familiars and spells known versus prepared all complicate a build
  plan. Start with single-class builds to level 12 with feats, class choices
  and items; add prestige classes and companions once the simple case is
  measured.

## 6. What was built (2026-10-27)

All seven steps of section 4, in order. Details live in the module docs:
`src/pfruleslawyer/search/CLAUDE.md` ("Options index"),
`src/pfruleslawyer/rag/CLAUDE.md` ("Builder mode"), `cli/CLAUDE.md`
(`pfrules --build`, `pfrules-builder-bench`), `src/pfruleslawyer/web/CLAUDE.md`
(`/api/build`) and `frontend/CLAUDE.md` ("Build mode").

**Traits (3.5).** 1,328 first-party trait and drawback pages indexed
title-only as `Traits`; the 114 campaign traits left out. The rules index was
rebuilt with them, and `pfrules-bench` stayed at 9/10. The other rows of 3.5
are still open (step 8).

**Options index (3.1).** `pf_options`, 16,435 options in 19,734 passages,
with facets as planned except `source_book` (the Section 15 product line
needs the cached HTML; not done). Two changes from the plan:

- **Embedder.** The plan's default (all-MiniLM-L6-v2) found 0.23 of the
  benchmark's expected options with the goal as one query (top 40) and 0.32
  with one query per kind. bge-small reached 0.33/0.41, bge-base 0.35/0.41,
  e5-base 0.32/0.40 and bge-large 0.40/0.50, so the options collection uses
  bge-large through sentence-transformers (2.5 minutes to embed on a GPU,
  about 1.3GB, loaded at server startup unless PFRULES_PRELOAD_OPTIONS=0). A BM25 lane fused by reciprocal rank added
  at most 0.04 and was dropped.
- **Facets in Chroma.** Chroma filters scalars only, so a class becomes
  `c_<class>`/`cl_<class>` keys; an unknown level is stored as 0 and passes
  every level filter rather than being guessed.

**Prerequisite graph (3.1, step 6).** `requires`/`required_by` from the
feat prerequisite lines, plus `counts_as` from "this feat counts as having
Combat Expertise for the purposes of..." (19 feats). `feat_chain` is a tool.

**Builder (3.2-3.4).** As planned, on the judge's loop: `search_options`,
`get_option` (takes up to ten names per call, so reading is cheap in tool
calls), `feat_chain`, `search_rules`, `follow_link`; no initial rules
search; prompt caching through block-level `cache_control` on the pinned SDK
(the history is re-read from cache each turn). The budget started at 15 as
planned and is 20: 13 of 20 goals used 14-15 calls on the first run, and
several surveys said the budget ran out. At the limit the final turn keeps
the tools with `tool_choice: none`: with the tools removed, Sonnet answered
with a thinking block and no text. Builds are JSON in the final message and
are checked mechanically (`check_build_legality`). CLI, `/api/build` and a
Build position on the web UI's mode switch.

**Measurements (3.6, `config/builder_benchmark.yaml`, Sonnet).**

| Run | Survey recall | Builds | Flagged feat placements | Cost | Mean time |
|---|---|---|---|---|---|
| raw `search_options`, goal as one query, bge-large | 0.40 (0.50 with one query per kind) | | | $0 | |
| builder, budget 15 | 0.75 (79/105) | 22 | 9 after checker fixes | $4.95 | 76s |
| builder, budget 20, granted feats listed | 0.78 (82/105) | 28 | 1 (a real one: Power Attack at BAB +0) | $5.93 | 85s |

The first run's 21 flags were mostly checker bugs, now fixed and unit
tested: an "A; B, C, or D" prerequisite read as four requirements, feats
granted by class features not counted, proficiency feats reported missing,
and "counts as" feats ignored. The builder's misses are mostly reasonable
alternatives (a red draconic bloodrager for the fire-and-rage goal instead of
the elemental bloodline; a wizard debuffer instead of witch hexes) plus a few
common feats left out under budget (Deadly Aim twice). The one "avoid" hit is
Sniper Goggles, which the sniper survey listed. Recall from a single run is
noisy; the 0.75 to 0.78 change is within that noise.

**What the model sees.** Tool results are plain text appended to the
history, re-read from cache on every later turn. On a sniper run (first
version, budget 15): 12 `search_options` calls returned about 2.2k
characters each (27k total), 5 `get_option` calls about 6.6k each (max 14k;
33k total) and one `search_rules` call 20k, about 80k characters (~20k
tokens) in all. Cost is mostly output tokens, thinking included (about
$0.11 of a $0.24 run), and cache writes of new tool results (about $0.11, mostly the full option
pages `get_option` delivers); cache reads were $0.02. A row's summary line is
the first sentence of the effect text, and for most feats that is the flavor
line ("Your quick ranged attacks make you difficult to locate" for Expert
Sniper) rather than the benefit, so rows alone say little about what a feat
does; Sonnet compensates by reading pages.

**Review of the search path (2026-10-27, later the same day).** Neither Jev
nor Haiku touches `search_options`: it is a bare bge-large query against
Chroma collapsed to the best passage per option. Jev reaches the builder only
through `search_rules`. Three findings, measured against the budget-20 run:

- 21 of its 23 missed options were never delivered to the model at all (only
  Hunter and Bloodrage were read and left out), so surfacing, not judgment,
  is the bottleneck.
- At 15 rows the bi-encoder alone missed plain cases: Combat Reflexes sat at
  rank 69 for "extra attacks of opportunity with a reach weapon", Spell Focus
  at 50 among feats for "make enemies fail saving throws against my spells".
  Reranking a 100-option pool with ms-marco or bge-reranker-large was a wash
  (Combat Reflexes 69 to 2 or 12, Enforcer 12 to 1, but Combat Patrol 14 to
  44 or 58 and Superior Summoning 7 to 50), so no reranker was added. The
  wider pool itself was what helped.
- Rows said little: the summary was the effect text's first sentence, the
  flavor line for feats ("Choose a school of magic." for Spell Focus; "This
  special ability can be placed only on ranged weapons." for every weapon
  property).

Two fixes, both free: the row summary now leads with the Benefit (items skip
the placement sentence; `pfrules-vectordb --rebuild-option-records` rewrites
`options.json` in 6 seconds without re-embedding; 5,594 of 16,435 summaries
changed), and `search_options` returns 30 rows by default instead of 15.
Raw per-kind recall went from 0.50 to 0.57 (the goal-only figure is top 40
either way and stayed at 0.40). The builder on the three goals whose misses
looked like surfacing failures, one run each, Sonnet:

| Goal | Survey before | Survey after | Cost before/after | Time before/after |
|---|---|---|---|---|
| reach-fighter | 5/6 (missed Enlarge Person) | 5/6 (same) | $0.27 / $0.25 | 67s / 60s |
| intimidate | 5/6 (missed Shatter Defenses) | 6/6 | $0.24 / $0.31 | 78s / 89s |
| gunslinger | 3/5 (missed Deadly Aim, Amateur Gunslinger) | 5/5 | $0.36 / $0.41 | 96s / 101s |

16/17 against 13/17 for the same three goals before, at about 10% more cost
from the larger tool results (cache writes 53-85k tokens against 41-73k).
Single runs are noisy; the full twenty-goal run has not been repeated
(`bench/builder-build-n30-benefit.json` holds these three). Still open from
the review: a mechanic-level recall benchmark (effect-phrased queries, which
is what the model sends, rather than goals), under which an embedder, a
lexical lane or a reranker could be judged; and the core races' standard
racial traits, which are one record per race, so the human Skilled trait
cannot be found by effect (the benchmark's `--check` passes it only because a
kitsune alternate trait shares the name).

**Next: Haiku browses, Sonnet builds (proposed 2026-10-27, not started).**
Sonnet as the whole builder costs about $0.30 per goal, five to ten times a
cite-mode answer. Proposed split:
1. Done (see the review above): rows lead with the Benefit.
2. Haiku decomposes the goal and runs `search_options` per mechanic and kind,
   returning a shortlist of 30-50 option names with a reason each. Its
   context holds rows only.
3. The shortlisted options are delivered to Sonnet in code, as numbered
   sources carrying the effect text rather than whole pages (archetype and
   class pages run 4-15k characters). Sonnet keeps `get_option`,
   `feat_chain` and `search_rules` for gaps and writes the survey and builds,
   in far fewer tool turns.
4. Measure on two or three goals before any full benchmark run (a full
   Sonnet run cost about $6; benchmark runs that make many paid calls need
   the user's go-ahead first).

**Open.** Step 8 (the rest of 3.5: ARG racial archetypes, more races,
character advancement, equipment, retraining). `source_book` facet. An
LLM-graded set (does the build serve the goal, are the trade-offs real) has
not been built; the benchmark is mechanical only. Haiku for browsing and
Sonnet for the answer (5, "Breadth versus token cost") was not tried;
Haiku as the whole builder answered one smoke-test goal in 36s (cost not recorded) but
was not benchmarked. Prestige classes, companions and multiclassing remain
out of scope as planned.
