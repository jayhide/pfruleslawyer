"""Builder mode: character options surveyed and builds proposed for a goal.

The user names a goal in plain words ("a PC who specializes in sniping") and
the model does the browsing: it decomposes the goal into mechanics, searches
the options index (``search.options``) by what options do, reads the full
text of every option it will name, and answers with a survey of the options
by kind, each cited ``[Sn]``, plus up to three proposed builds as a JSON
block. It is the judge's loop (``answer_rules_question``) with its own
prompt, three more tools, a larger tool budget and no initial rules search.

Every option named in the survey must have been read with ``get_option`` in
the same conversation, which registers it as a numbered source; the builds
are checked mechanically afterwards (``check_build_legality``): each feat
must be an indexed feat whose feat prerequisites were taken earlier and whose
BAB, character level and skill rank minimums are met at the level it is
taken.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field

import anthropic

from pfruleslawyer.rag.rules_lawyer import (
    Colors,
    Conversation,
    RulesAnswer,
    answer_rules_question,
    format_citations,
    format_section_for_judge,
)
from pfruleslawyer.search import RulesVectorStore
from pfruleslawyer.search.option_facets import KINDS
from pfruleslawyer.search.options import (
    SEARCH_DEFAULT_N,
    SEARCH_MAX_N,
    OptionsIndex,
    _strip_paren,
    format_feat_chain,
    format_row,
    normalize_name,
)

# Browsing needs more calls than a ruling: one search per mechanic and kind,
# a few batched reads, a feat chain or two.
# 15 was binding on the first benchmark run: 13 of 20 goals used 14-15 calls
# and several surveys said the budget ran out before they could read a class.
BUILDER_MAX_TOOL_CALLS = 20
BUILDER_MAX_TOKENS = 16000
DEFAULT_BUILD_LEVEL = 12
GET_OPTION_MAX_NAMES = 10
# Same-titled variants delivered for one name ("Sniping" has two Paizo versions)
GET_OPTION_MAX_VARIANTS = 3

SEARCH_OPTIONS_TOOL = {
    "name": "search_options",
    "description": (
        "Search Pathfinder 1e character options (feats, spells, archetypes, traits, races and alternate "
        "racial traits, class features, class options such as talents, hexes, domains and bloodlines, and "
        "items) by WHAT THEY DO. Describe the effect you want in plain words (\"reduce the Stealth penalty "
        "for sniping\", \"extra attacks of opportunity with a reach weapon\"), not option names. Returns "
        "compact rows: title, kind, who can take it, a one-line effect and prerequisites. Rows are not "
        "sources: read an option with get_option before naming it in your answer."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "The effect or mechanic wanted, in plain words"},
            "kind": {"type": "string", "enum": KINDS,
                     "description": "Only options of this kind. class_feature = features of a class or prestige "
                                    "class; class_option = talents, hexes, arcana, domains, bloodlines, mysteries..."},
            "classes": {"type": "array", "items": {"type": "string"},
                        "description": "Keep class-bound options (spells, archetypes, class features and options) to "
                                       "these classes; options open to anyone (feats, traits, items) still appear"},
            "max_level": {"type": "integer", "description": "Only options available by this character level"},
            "race": {"type": "string", "description": "Keep race-bound options to this race (e.g. halfling)"},
            "n": {"type": "integer", "description": f"Rows to return (default {SEARCH_DEFAULT_N}, max {SEARCH_MAX_N})"},
        },
        "required": ["query"],
    },
}

GET_OPTION_TOOL = {
    "name": "get_option",
    "description": (
        f"Read the full rules text of up to {GET_OPTION_MAX_NAMES} options by exact name, as given in "
        "search_options rows. Each is delivered as a numbered SOURCE you can cite. Read every option before "
        "you name it in the survey or put it in a build."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "names": {"type": "array", "items": {"type": "string"}, "maxItems": GET_OPTION_MAX_NAMES},
            "kind": {"type": "string", "enum": KINDS, "description": "Prefer options of this kind when a name is shared"},
        },
        "required": ["names"],
    },
}

FEAT_CHAIN_TOOL = {
    "name": "feat_chain",
    "description": (
        "The prerequisite tree of a feat: the feats it requires (recursively) and the feats that build on it "
        "(two steps). Use it to plan feat order and to find follow-up feats."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Exact feat name"}},
        "required": ["name"],
    },
}

BUILDER_TOOLS = [SEARCH_OPTIONS_TOOL, GET_OPTION_TOOL, FEAT_CHAIN_TOOL]

BUILDER_SYSTEM_PROMPT = """You are a Pathfinder 1st Edition character-building assistant. A player describes what they want their character to do; you find the options in the rules that serve that goal, explain how they fit together, and propose builds.

Tools:
- search_options: find options by what they do, filtered by kind, class, level and race. Rows only; not citable
- get_option: read options in full by exact name (up to 10 per call); each becomes a citable SOURCE
- feat_chain: a feat's prerequisites and the feats that build on it
- search_rules: the rules text behind a mechanic (how sniping works, sneak attack range, what a dirty trick does)
- follow_link: read a link from the rules text

How to work:
1. Decompose the goal into the mechanics that deliver it before searching. For sniping: ranged attacks from Stealth, the Stealth penalty for sniping, precision damage at range (sneak attack only within 30 ft), surprise and initiative, concealment, staying hidden after attacking. Check the mechanic itself with search_rules when its limits matter to the build.
2. Browse per mechanic and per kind: one search_options per mechanic, phrased as the effect wanted, then filtered passes (kind=feat, archetype, class_option, trait, spell, item, racial_trait, class_feature) for kinds the first passes under-covered. Traits and items belong in every survey. Use classes/max_level/race filters once the user or the goal fixes them.
3. Shortlist, then read with get_option everything you will name, batching names. Never state a prerequisite, level, bonus, price or action cost that you did not read in a delivered source. If you know an option from memory but cannot find it with the tools, do not name it: it may be third-party, chained-class or misremembered.
4. Plan feat order with feat_chain so every build's chain is satisfiable at the level each feat is taken.

You have a budget of tool calls per request, and each tool result batch says how many are left. Several calls in one turn are fine and save time. Spend roughly half on browsing, then read in batches; stop browsing when new searches return options you already have.

Scope: Paizo options only, as indexed. The chained (core) barbarian, monk, rogue and summoner are not in the index; use the unchained versions and say so if the user asks for a chained class. Do not propose campaign traits, mythic options or prestige classes unless asked. Builds are single-class unless multiclassing is what the goal is about.

Your answer has two parts.

Part 1, the survey (markdown): the options that bear on the goal, grouped under these headings in this order, leaving out empty groups: Race and racial traits, Traits, Classes and archetypes, Class features and class options, Feats (in prerequisite-chain order), Spells, Items. One line per option: its name in bold, what it contributes to the goal, and its citation right after, like **Expert Sniper**: reduces the sniping Stealth penalty by 10 [S4]. Cite only sources you read with get_option, search_rules or follow_link, using the SOURCE number from the delivered heading. The survey is fact: no opinion beyond what each option contributes.

Part 2, zero to three proposed builds, as a single JSON object in a ```json code block at the very end of your answer and nowhere else, of the form:
```json
{"builds": [{
  "name": "Short name",
  "summary": "One sentence: how this build delivers the goal.",
  "race": "Halfling", "alternate_racial_traits": ["Warslinger"],
  "class": "slayer", "archetype": null, "traits": ["Reactionary", "Deadeye Bowman"],
  "levels": [
    {"level": 1, "feats": [{"name": "Point-Blank Shot"}], "class_features": ["Studied target"], "choices": []},
    {"level": 2, "feats": [{"name": "Precise Shot", "via": "slayer talent: ranger combat style", "ignores_prereqs": false}], "class_features": [], "choices": ["Slayer talent: Ranger Combat Style (archery)"]}
  ],
  "items": [{"name": "Sniping", "when": "level 6"}],
  "tradeoff": "One sentence on what this build gives up."
}]}
```
- One entry per level from 1 to the target level (12 unless the user names another). List every feat the character gains at that level under "feats", with its name exactly as indexed, including feats a class feature or racial trait grants outright (a brawler's Improved Unarmed Strike, a warpriest's Weapon Focus); "via" says where a feat comes from when it is not a general feat slot (racial bonus feat, fighter bonus feat, slayer talent, the granting class feature). Set "ignores_prereqs" to true for a feat granted outright by name, or when the granting feature's text says its feats ignore prerequisites (a ranger combat style, monk bonus feats); a bonus feat slot where the player chooses the feat (fighter bonus feats) does not ignore them
- The builds are your suggestions, so you may judge which options are strongest; say what each build trades away. Prerequisites must be met in the order given
- If the request is only for options (no build wanted), or a follow-up does not change the builds, return {"builds": []}

Follow-ups ("make it a halfling", "no Occult Adventures", "take it to 20", "swap the rogue for a slayer") continue the same conversation: earlier sources keep their numbers; search and read more as needed, and give the full revised answer in the same two parts."""

BUILDER_LIMIT_NOTE = ("The tool-call limit is reached. Write your final answer now from the sources already "
                      "delivered, in the two parts: the survey, then the builds JSON block.")

BUILDER_PROMPT_TEMPLATE = """## Character goal

{question}

Decompose the goal into mechanics, browse the options for each, read what you will name, then answer in the two parts described."""

BUILDER_FOLLOWUP_TEMPLATE = """## Follow-up

{question}

Answer in the context of the conversation so far. Sources already delivered keep their SOURCE numbers. Search and read more options as the change needs, then give the full revised answer in the same two parts (survey, then the builds JSON block)."""


def _section_result(store: RulesVectorStore, uid: str) -> dict | None:
    """A section as the registry and format_section_for_judge expect it."""
    record = store._load_sections().get(uid)
    if record is None:
        return None
    return {
        "id": uid,
        "title": record["title"],
        "source_name": record.get("source_name") or record.get("source_file"),
        "source_file": record.get("source_file"),
        "content": record.get("content", ""),
    }


def make_tool_handlers(index: OptionsIndex, store: RulesVectorStore) -> dict:
    """Handlers for the builder's tools, keyed by tool name."""

    def search_options(inp: dict, registry) -> str:
        kind = inp.get("kind") or None
        rows = index.search(
            inp["query"], kind=kind, classes=inp.get("classes") or None,
            max_level=inp.get("max_level"), race=inp.get("race") or None,
            n=int(inp.get("n") or SEARCH_DEFAULT_N),
        )
        if not rows:
            return "No options matched. Try a broader description or fewer filters."
        read = registry.ids
        lines = []
        for i, rec in enumerate(rows, 1):
            row = format_row(rec, i)
            if rec["id"] in read:
                row = row.replace("\n", " (already read)\n", 1)
            lines.append(row)
        return "\n".join(lines)

    def get_option(inp: dict, registry) -> str:
        names = list(inp.get("names") or [])[:GET_OPTION_MAX_NAMES]
        out = []
        for name in names:
            recs = index.find(name, kind=inp.get("kind") or None)
            exact = [r for r in recs if normalize_name(_strip_paren(r["title"])) == normalize_name(_strip_paren(name))
                     or normalize_name(r["title"]) == normalize_name(name)]
            if not exact:
                near = ", ".join(r["title"] for r in recs[:6])
                out.append(f"## No option named \"{name}\"" + (f". Did you mean: {near}?" if near else "."))
                continue
            for rec in exact[:GET_OPTION_MAX_VARIANTS]:
                result = _section_result(store, rec["id"])
                if result is None:
                    continue
                n = registry.register(result)
                text = format_section_for_judge(result["title"], result["source_name"], result["content"],
                                                heading_prefix=f"# SOURCE {n}:")
                out.append(text)
            if len(exact) > GET_OPTION_MAX_VARIANTS:
                out.append(f"*{len(exact) - GET_OPTION_MAX_VARIANTS} more options share the name \"{name}\"; "
                           f"pass kind to narrow.*")
        return "\n\n---\n\n".join(out) if out else "No names given."

    def feat_chain(inp: dict, registry) -> str:
        chain = index.feat_chain(inp["name"])
        if chain is None:
            return f"No feat named \"{inp['name']}\"."
        return format_feat_chain(chain)

    return {"search_options": search_options, "get_option": get_option, "feat_chain": feat_chain}


@dataclass
class BuildAnswer:
    """A builder answer: the survey text, the parsed builds and the sources."""
    text: str                                              # survey markdown, builds JSON removed
    builds: list[dict] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    conversation: Conversation | None = None
    cost_usd: float | None = None
    tool_calls: int = 0
    tokens: dict = field(default_factory=dict)
    raw: str = ""
    builds_unparsed: bool = False                          # the final message had no readable builds JSON


_JSON_FENCE_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)


def parse_builds(text: str) -> tuple[str, list[dict] | None]:
    """Split a builder answer into the survey text and its builds.

    Takes the last ```json block holding a "builds" list. Returns the text
    without that block and the builds, or None for the builds when there is
    no parseable block.
    """
    for m in reversed(list(_JSON_FENCE_RE.finditer(text))):
        try:
            data = json.loads(m.group(1), strict=False)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and isinstance(data.get("builds"), list):
            survey = (text[:m.start()] + text[m.end():]).strip()
            return survey, [b for b in data["builds"] if isinstance(b, dict)]
    return text.strip(), None


def build_character(
    goal: str,
    model: str = "sonnet",
    verbose: bool = False,
    timing: bool = False,
    store: RulesVectorStore | None = None,
    options: OptionsIndex | None = None,
    conversation: Conversation | None = None,
    level: int | None = None,
    client: anthropic.Anthropic | None = None,
    max_tool_calls: int = BUILDER_MAX_TOOL_CALLS,
) -> BuildAnswer:
    """Survey the options for a character goal and propose builds.

    `conversation` continues an earlier answer (follow-ups). `level` names
    the target level of the builds when the goal does not.
    """
    store = store or RulesVectorStore()
    options = options or OptionsIndex(store=store)
    question = goal if level is None else f"{goal}\n\nTarget level: {level}."
    answer: RulesAnswer = answer_rules_question(
        question, n_results=5, model=model, verbose=verbose, timing=timing, store=store,
        conversation=conversation, system_prompt=BUILDER_SYSTEM_PROMPT,
        prompt_template=BUILDER_PROMPT_TEMPLATE, followup_template=BUILDER_FOLLOWUP_TEMPLATE,
        client=client, extra_tools=BUILDER_TOOLS, tool_handlers=make_tool_handlers(options, store),
        max_tool_calls=max_tool_calls, initial_search=False, max_tokens=BUILDER_MAX_TOKENS,
        cache_prompt=True, limit_note=BUILDER_LIMIT_NOTE,
    )
    survey, builds = parse_builds(answer.text)
    if builds is None:
        print(f"{Colors.YELLOW}[Builder] no builds JSON in the final message{Colors.RESET}", file=sys.stderr)
    return BuildAnswer(
        text=survey, builds=builds or [], citations=answer.citations, sources=answer.sources,
        conversation=answer.conversation, cost_usd=answer.cost_usd, tool_calls=answer.tool_calls,
        tokens=answer.tokens, raw=answer.text, builds_unparsed=builds is None,
    )


# -- legality ---------------------------------------------------------------

FULL_BAB = {"barbarian", "unchained barbarian", "fighter", "paladin", "ranger", "cavalier", "gunslinger",
            "antipaladin", "samurai", "brawler", "bloodrager", "slayer", "swashbuckler", "unchained monk"}
HALF_BAB = {"wizard", "sorcerer", "witch", "arcanist", "psychic"}


def base_attack_bonus(cls: str | None, level: int) -> int | None:
    """BAB of a single-class character, or None for an unknown class."""
    if not cls:
        return None
    c = cls.strip().lower()
    if c in FULL_BAB:
        return level
    if c in HALF_BAB:
        return level // 2
    # every other class in the index has the medium progression
    return level * 3 // 4


# Proficiency feats are usually granted by the class (a fighter's Shield
# Proficiency), which the check cannot see, so they are never reported missing.
_PROFICIENCY_RE = re.compile(r"\bproficiency\b|\bproficient\b", re.I)

_SKILL_RANKS_RE = re.compile(r"([A-Z][A-Za-z ()]+?)\s+(\d+)\s+ranks?")


def prerequisite_groups(prereq: str) -> list[list[str]]:
    """Prerequisite clauses as groups of alternatives.

    Semicolons separate requirements. Within a part, a list ending ", or C"
    ("base attack bonus +6, brawler's flurry class feature, or flurry of blows
    class feature") is one group of alternatives; otherwise each comma-separated
    clause is its own requirement and "A or B" inside it is a group.
    """
    groups = []
    for part in prereq.split(";"):
        if re.search(r",\s*or\b", part):
            clauses = [part]
            splitter = r",|\bor\b"
        else:
            clauses = part.split(",")
            splitter = r"\bor\b"
        for clause in clauses:
            alts = [a.strip(" .") for a in re.split(splitter, clause) if a.strip(" .")]
            if alts:
                groups.append(alts)
    return groups


def _clause_met(clause: str, lvl: int, bab: int | None, taken: set[str], index) -> bool | str | None:
    """Whether one prerequisite alternative is met at `lvl`.

    True when met, a description of what is missing when not, and None when
    the clause is something this check does not judge (ability scores,
    class features, caster level, a feat it cannot resolve).
    """
    m = re.search(r"base attack bonus\s*\+?(\d+)", clause, re.I)
    if m:
        need = int(m.group(1))
        if bab is None:
            return None
        return True if bab >= need else f"BAB +{need} (has +{bab})"
    m = re.search(r"character level\s*(\d+)", clause, re.I)
    if m:
        need = int(m.group(1))
        return True if lvl >= need else f"character level {need}"
    m = _SKILL_RANKS_RE.search(clause)
    if m:
        need = int(m.group(2))
        return True if lvl >= need else f"{m.group(1).strip()} {need} ranks"
    if _PROFICIENCY_RE.search(clause):
        return None
    key = normalize_name(_strip_paren(clause))
    if key and any(r["kind"] == "feat" and normalize_name(_strip_paren(r["title"])) == key
                   for r in index.find(clause, kind="feat")):
        return True if key in taken else f"{_strip_paren(clause).strip()} first"
    return None


def _take(rec: dict, taken: set[str], index) -> None:
    """Record a feat as taken, with any feat its text says it counts as."""
    taken.add(normalize_name(_strip_paren(rec["title"])))
    for uid in rec.get("counts_as") or []:
        other = index.records.get(uid)
        if other:
            taken.add(normalize_name(_strip_paren(other["title"])))


def check_build_legality(build: dict, index: OptionsIndex) -> dict:
    """Problems with a build's feats in the order taken.

    Checks that each feat is an indexed feat, that the feats named in its
    prerequisite line were taken at an earlier level or earlier in the same
    level (any one of an "or" group), and that its BAB, character level and
    skill rank minimums are met (ranks are capped at character level). A feat
    named in a level's class features or choices counts as taken (a brawler's
    Improved Unarmed Strike), and so does any feat a taken feat's text says it
    counts as (Dirty Fighting for Combat Expertise; the scope of that wording is
    not checked). Feats marked ``ignores_prereqs`` are only checked for
    existence. Ability score, caster level, class feature and proficiency
    prerequisites are not checked.
    """
    problems: list[str] = []
    taken: set[str] = set()
    cls = (build.get("class") or "").lower()
    levels = sorted((l for l in build.get("levels") or [] if isinstance(l, dict)), key=lambda l: l.get("level", 0))
    for entry in levels:
        lvl = int(entry.get("level") or 0)
        bab = base_attack_bonus(cls, lvl)
        # Feats a class feature grants ("Improved Unarmed Strike (bonus feat)")
        for granted in list(entry.get("class_features") or []) + list(entry.get("choices") or []):
            for name in re.split(r":|;", str(granted)):
                recs = [r for r in index.find(name.strip(), kind="feat") if r["kind"] == "feat"
                        and normalize_name(_strip_paren(r["title"])) == normalize_name(_strip_paren(name))]
                if recs:
                    _take(recs[0], taken, index)
        for feat in entry.get("feats") or []:
            name = feat.get("name") if isinstance(feat, dict) else str(feat)
            if not name:
                continue
            recs = [r for r in index.find(name, kind="feat") if r["kind"] == "feat"
                    and normalize_name(_strip_paren(r["title"])) == normalize_name(_strip_paren(name))]
            if not recs:
                problems.append(f"level {lvl}: {name} is not an indexed feat")
                taken.add(normalize_name(_strip_paren(name)))
                continue
            rec = recs[0]
            ignores = isinstance(feat, dict) and feat.get("ignores_prereqs")
            if not ignores and rec.get("prerequisites"):
                for group in prerequisite_groups(rec["prerequisites"]):
                    verdicts = [_clause_met(alt, lvl, bab, taken, index) for alt in group]
                    if None in verdicts or any(v is True for v in verdicts):
                        continue  # met, or holds something this check cannot judge
                    problems.append(f"level {lvl}: {name} needs {' or '.join(v for v in verdicts)}")
            _take(rec, taken, index)
    return {"name": build.get("name") or "build", "problems": problems}


# -- rendering --------------------------------------------------------------

def format_builds(builds: list[dict], legality: list[dict] | None = None) -> str:
    """Plain-text level tables for the CLI."""
    out = []
    for i, b in enumerate(builds, 1):
        head = f"Build {i}: {b.get('name', '')}"
        out.append(head)
        out.append("=" * len(head))
        if b.get("summary"):
            out.append(b["summary"])
        who = [b.get("race"), b.get("class"), b.get("archetype") and f"({b['archetype']})"]
        out.append("  " + " ".join(w for w in who if w))
        if b.get("alternate_racial_traits"):
            out.append(f"  Racial traits: {', '.join(b['alternate_racial_traits'])}")
        if b.get("traits"):
            out.append(f"  Traits: {', '.join(b['traits'])}")
        for entry in b.get("levels") or []:
            feats = []
            for f in entry.get("feats") or []:
                if isinstance(f, dict):
                    feats.append(f["name"] + (f" ({f['via']})" if f.get("via") else ""))
                else:
                    feats.append(str(f))
            bits = feats + list(entry.get("choices") or []) + list(entry.get("class_features") or [])
            out.append(f"  {entry.get('level', '?'):>2}: {'; '.join(bits) if bits else '-'}")
        if b.get("items"):
            items = [f"{it['name']} ({it['when']})" if isinstance(it, dict) and it.get("when")
                     else (it["name"] if isinstance(it, dict) else str(it)) for it in b["items"]]
            out.append(f"  Items: {', '.join(items)}")
        if b.get("tradeoff"):
            out.append(f"  Trade-off: {b['tradeoff']}")
        if legality and i <= len(legality) and legality[i - 1]["problems"]:
            out.append("  Legality check:")
            out.extend(f"    ! {p}" for p in legality[i - 1]["problems"])
        out.append("")
    return "\n".join(out)


def format_build_answer(answer: BuildAnswer, index: OptionsIndex | None = None) -> str:
    """Survey, build tables (with the legality check when an index is given) and cited sources."""
    parts = [answer.text.strip(), ""]
    if answer.builds:
        legality = [check_build_legality(b, index) for b in answer.builds] if index else None
        parts.append(format_builds(answer.builds, legality))
    elif answer.builds_unparsed:
        parts.append("(The builder returned no builds block.)\n")
    parts.append(format_citations(answer.citations))
    return "\n".join(parts)


def builder_interactive(model: str = "sonnet", verbose: bool = False, timing: bool = False) -> None:
    """REPL: a goal, then follow-ups that revise the builds."""
    print("Pathfinder 1e character builder")
    print("Describe the character you want. After an answer, further messages are follow-ups")
    print("(\"make it a halfling\", \"take it to 20\"); type 'new' to start over, 'quit' to stop.\n")
    store = RulesVectorStore()
    store.warmup()
    index = OptionsIndex(store=store)
    index.warmup()
    conversation: Conversation | None = None
    while True:
        try:
            goal = input("Follow-up: " if conversation else "Goal: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break
        if not goal:
            continue
        if goal.lower() in ("quit", "exit", "q"):
            print("Goodbye!")
            break
        if goal.lower() in ("new", "reset", "/new"):
            conversation = None
            print("Starting over.\n")
            continue
        try:
            answer = build_character(goal, model=model, verbose=verbose, timing=timing, store=store,
                                     options=index, conversation=conversation)
            conversation = answer.conversation
            print("\n" + format_build_answer(answer, index))
        except Exception as e:
            print(f"{Colors.RED}Error: {e}{Colors.RESET}\n", file=sys.stderr)
