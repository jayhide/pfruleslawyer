# Cite mode review, October 2026

Cite mode (`pfrules --cite`, `POST /api/cite`) returns the judge's research as verified verbatim
quotations instead of a ruling. On 2026-10-22 it was measured for the first time with
`pfrules-answer-bench --mode cite` on the community questions (`config/community_questions.yaml`, 77 at the time; one was cut afterwards, see below),
and four reviewers read every result by topic. This note records what was found and what was changed,
so the next run can be compared against it.

## How it is measured

`pfrules-answer-bench --mode cite` renders the quotes in order (section, label, `**key**` phrase in
bold) and asks a grader model three things: could a careful reader reconstruct the accepted answer
from the quotes alone (`correct` / `partial` / `wrong`, scored 1 / 0.5 / 0), is the deciding quote
first (`ordering` good / poor), and do the bold spans mark the decisive words (`emphasis` good /
poor / none). The grader is a model and was wrong in about 1 case in 10 (usually too harsh on
secondary points the question did not ask about), so verdict changes need a human look.

## Baseline (prompt before 2026-10-22, no bold spans yet)

Sonnet researcher and grader, Jev reranker, 4 workers: 14 min of judge time, $7.05.

| | questions | correct | partial | wrong | score |
|---|---|---|---|---|---|
| all | 76 | 53 | 19 | 4 | 0.82 |
| FAQ-backed | 34 | 23 | 8 | 3 | 0.79 |
| rules text | 42 | 30 | 11 | 1 | 0.85 |
| combat | 28 | 22 | 4 | 2 | 0.86 |
| magic | 22 | 15 | 6 | 1 | 0.82 |
| options | 17 | 11 | 5 | 1 | 0.79 |
| items | 6 | 5 | 1 | 0 | 0.92 |

The run had 77 questions; `monk-flurry-with-claws` was cut from the set afterwards because its answer
turns on the core (chained) monk's flurry text, which is not indexed (only the unchained classes are).
The table leaves it out (it graded partial as citations and wrong as a ruling, so neither score moves).

Ordering was judged good on 58 and poor on 19. Quotes averaged 7.0 per question; 5 were dropped
as not verbatim across the run. For comparison the ruling benchmark scored 0.83 the same day, so
the quotes carry nearly as much as the ruling does. The two modes fail on different questions:
13 were correct as a ruling but not as citations, 11 the other way round.

## What the reviewers found

Retrieval was rarely the problem. In most non-correct cases the deciding text was in a section the
tool had read. The failure patterns, most common first:

1. **Padding toward the cap.** "At most ten" was treated as a target: 7-10 quotes was typical, the
   tail being glossary definitions ("an attack with a projectile weapon"), table rows, bare headings
   ("Mutagen (Su)"), the same rule restated from a parallel page, and in a few cases rules from
   another subsystem (eidolon evolutions) standing in for the rule asked about. Padding is where the
   misleading quotes crept in and what made ordering look poor.
2. **"Deciding rule first" read as "the named subject's own text first".** The sentence that answers
   the question's verb (does it provoke? what do I roll against?) usually lives in a general rule or
   a FAQ, and sat third or later behind the named ability's description or a table row. Quotes were
   also grouped by section rather than ordered by decisiveness. When a FAQ with the question as its
   title was retrieved, it led and the output was consistently excellent.
3. **Quotes cut one sentence short.** The sentence that restates the question was quoted, not the one
   that resolves it: the vampire template's "certain attacks can slay vampires" without the list that
   follows, an example without its setup sentence, "Yes." without the FAQ's reasoning, a list intro
   ending in a colon, Combat Reflexes as a heading only.
4. **No search for the refining rule.** Once the first-pass context yielded an answer the model
   stopped; it did not search for a mechanic the question named (Power Attack), a hook in the text
   it had ("as if the creature's size had increased", "this is a revised ruling"), or the FAQ for the
   interaction itself, which was indexed in at least four cases (magic arrows and material DR, ray
   damage bonuses, spell combat and haste, SLAs as prerequisites).
5. **One-sided evidence without a note.** Where quoted rules pointed both ways (object AC versus
   sunder, "last spell trumps" versus "mental controls don't interfere") nothing signalled which
   governs, and the `source: 0` entry was emitted only once across the run.
6. **Three empty results.** The final message held no citations JSON although every needed section
   had been delivered; a single JSON slip (most likely a literal newline inside a quote) lost the
   whole question.

Coverage gaps surfaced along the way, for `docs/content-coverage-audit.md`: the core (chained) Monk,
Rogue, Barbarian and Summoner class pages (questions that rest on them are kept out of the benchmark), the APG archetype rules page, multiclassing and
retraining, the Bestiary dragon rules, and prestige-class Requirements blocks (Mystic Theurge's is
empty). The CRB Intimidate FAQ is not indexed. Two reference answers have questionable asides
(druid wild shape size at 6th level; see `druid-armor-wild-shape`).

## What changed on 2026-10-22

- **Key phrase.** Each citation now carries a `key`: the clause inside the quote that the question
  turns on, verified as a substring of the quote and rendered bold (terminal bold or `**` in the CLI,
  a highlighted `<strong>` in the web UI, `**` for the grader).
- **Prompt rewrite** (`CITE_SYSTEM_PROMPT`), addressing patterns 1-5 generically: write the one-sentence
  answer to yourself and lead with the passage behind it; order by decisiveness and interleave
  sources; three to six quotes, at most eight; quote the resolving sentence and the consequence rules,
  include antecedents, never a heading, table row or list intro; drop glossary and other-subsystem
  quotes; search by name for anything the question names, follow "as if" hooks, make one search for
  the interaction itself; add a `source: 0` note on conflicts; the reply must end with the JSON.
- **Code.** JSON parsed with `strict=False`; one tool-less repair turn when the final message has no
  citations object; duplicate quote text skipped; heading-only quotes dropped; cap lowered to 8;
  `CiteResult` carries `cost_usd` and `tool_calls`.
- **Benchmark.** `pfrules-answer-bench --mode cite` with the grader above, `--regrade` support, and
  `raw` kept in the report for unparsed cases.

## Next

The rewritten prompt was not measured: the API usage limit was reached as the second run started.
To compare:

```bash
poetry run pfrules-answer-bench --mode cite --workers 4 --save bench/cite_v2.json --compare bench/cite_baseline.json
```

Then read the verdict changes by hand (the grader is noisy), check that the quote count fell without
the score falling, and look at `emphasis` for the first time. The baseline report is
`bench/cite_baseline.json` (untracked). Follow the guidance in the project memory on prompt tuning:
a gain must hold on questions the prompt was not written against.
