"""Facets and effect text for the character options index.

Each option section (a feat, spell, archetype, trait, item, class option or
class feature) is turned into an ``OptionRecord``: what kind of option it is,
who can take it, at what level, its prerequisites, its price, and the part of
its text that says what it does. Everything is parsed from the structure
d20pfsrd already gives the pages (the ``**Level**`` line of a spell, the
``**Prerequisite(s)**`` line of a feat, the URL folder of an archetype). A
facet that cannot be parsed is left empty, never guessed: the builder reads
the option's text when it needs more.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

# Section categories that are options a player picks, and the kind each maps to.
CATEGORY_KINDS: dict[str, str] = {
    "Feats": "feat",
    "Spells": "spell",
    "Archetypes": "archetype",
    "Traits": "trait",
    "Races": "race",
    "Alternate Racial Traits": "racial_trait",
    "Weapons": "item",
    "Wondrous Items": "item",
    "Specific Magic Weapons": "item",
    "Specific Magic Armor": "item",
    "Rings": "item",
    "Rods": "item",
    "Staves": "item",
    "Weapon Special Abilities": "item",
    "Armor Special Abilities": "item",
    "Classes": "class_feature",
}

# Class option categories: one page per choice a class makes, and the classes
# that choose from the list. Only the classes whose own feature names the
# list; an archetype that grants access (ninja tricks for a rogue archetype)
# is left to the text.
CLASS_OPTION_CATEGORIES: dict[str, list[str]] = {
    "Alchemist Discoveries": ["alchemist"],
    "Arcane Discoveries": ["wizard"],
    "Arcane Schools": ["wizard"],
    "Arcanist Exploits": ["arcanist"],
    "Bardic Masterpieces": ["bard"],
    "Bloodrager Bloodlines": ["bloodrager"],
    "Cavalier Orders": ["cavalier"],
    "Cleric Domains": ["cleric"],
    "Emotional Foci": ["spiritualist"],
    "Inquisitions": ["inquisitor"],
    "Investigator Talents": ["investigator"],
    "Magus Arcana": ["magus"],
    "Ninja Tricks": ["ninja"],
    "Oracle Curses": ["oracle"],
    "Oracle Mysteries": ["oracle"],
    "Psychic Disciplines": ["psychic"],
    "Rage Powers": ["barbarian", "unchained barbarian"],
    "Rogue Talents": ["rogue", "unchained rogue"],
    "Samurai Orders": ["samurai"],
    "Shaman Spirits": ["shaman"],
    "Skald Sagas": ["skald"],
    "Slayer Talents": ["slayer"],
    "Sorcerer Bloodlines": ["sorcerer"],
    "Witch Hexes": ["witch"],
}
for _category in CLASS_OPTION_CATEGORIES:
    CATEGORY_KINDS[_category] = "class_option"

KINDS = sorted(set(CATEGORY_KINDS.values()))

# Item subkinds by category; wondrous items take their slot instead.
ITEM_SUBKINDS = {
    "Weapons": "weapon",
    "Specific Magic Weapons": "magic_weapon",
    "Specific Magic Armor": "magic_armor",
    "Rings": "ring",
    "Rods": "rod",
    "Staves": "staff",
    "Weapon Special Abilities": "weapon_ability",
    "Armor Special Abilities": "armor_ability",
}

# Feat folders kept out of the options index: monster feats are for monsters,
# and the achievement, betrayal, caravan, damnation and local feats belong to
# optional subsystems or one campaign. Story feats stay (they are a normal
# choice for any character with the right background).
EXCLUDED_FEAT_FOLDERS = {
    "monster-feats", "achievement-feats", "betrayal-feats", "caravan-feats",
    "damnation-feats", "local-feats",
}

# Class-feature sections that are not options or mechanics: the level table
# and the boilerplate blocks every class has.
_SKIPPED_CLASS_FEATURE_RE = re.compile(r"^(Table:|Weapon and Armor Proficiency\b|Class Skills\b|Alignment\b|Hit Die\b)")

# Spell casters by casting progression: the character level at which spell
# level L becomes available. Classes not listed have no level facet.
_NINE_LEVEL_PREPARED = {"wizard", "cleric", "druid", "witch", "shaman", "arcanist", "psychic"}
_NINE_LEVEL_SPONTANEOUS = {"sorcerer", "oracle"}
_SIX_LEVEL = {"bard", "magus", "inquisitor", "alchemist", "summoner", "unchained summoner", "skald",
              "investigator", "hunter", "warpriest", "mesmerist", "occultist", "spiritualist"}
_FOUR_LEVEL = {"paladin", "antipaladin", "ranger", "bloodrager", "medium"}


def spell_unlock_level(cls: str, spell_level: int) -> int | None:
    """Character level at which `cls` can first cast a spell of `spell_level`."""
    if cls in _NINE_LEVEL_PREPARED:
        return 1 if spell_level == 0 else 2 * spell_level - 1
    if cls in _NINE_LEVEL_SPONTANEOUS:
        return 1 if spell_level <= 1 else 2 * spell_level
    if cls in _SIX_LEVEL:
        return 1 if spell_level == 0 else 3 * spell_level - 2
    if cls in _FOUR_LEVEL:
        return None if spell_level == 0 else 3 * spell_level + 1
    return None


_MD_LINK_RE = re.compile(r'\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)')
_BARE_URL_RE = re.compile(r'<?https?://\S+>?')
_ANCHOR_RE = re.compile(r'\s*\{#[^}]*\}')


def clean(text: str) -> str:
    """Markdown to plain text for embedding and display: links unwrapped, anchors and emphasis dropped."""
    text = _MD_LINK_RE.sub(r'\1', text)
    # a link nested inside a link leaves "[text]" behind
    text = re.sub(r'\[([^\]]*)\]', r'\1', text)
    text = _BARE_URL_RE.sub('', text)
    text = _ANCHOR_RE.sub('', text)
    text = text.replace('\\*', '').replace('\\_', '_')
    text = re.sub(r'\*\*|__', '', text)
    text = re.sub(r'(?<!\w)\*(?!\s)|(?<!\s)\*(?!\w)', '', text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()



def _block_after(content: str, label: str, stop: list[str]) -> str | None:
    """Text after an all-caps divider (DESCRIPTION, EFFECT) up to the next stop divider."""
    m = re.search(rf'^\s*{label}\s*$', content, re.M)
    if not m:
        return None
    rest = content[m.end():]
    end = len(rest)
    for s in stop:
        sm = re.search(rf'^\s*{s}\s*$', rest, re.M)
        if sm:
            end = min(end, sm.start())
    return rest[:end].strip()


_BOLD_FIELD_RE = r'\*\*{name}\*\*\s*:?\s*'


def bold_field(content: str, *names: str) -> str | None:
    """The text of a `**Name**: ...` paragraph (first match among names), up to the next bold field."""
    for name in names:
        m = re.search(r'\*\*' + name + r'\*\*\s*:?\s*(.+?)(?=\n\s*\n|\n\s*\*\*[A-Z][^*\n]{0,40}\*\*|\Z)', content, re.S)
        if m:
            return m.group(1).strip()
    return None


_PREREQ_NAMES = (r'Prerequisites?\s*\(s\)', r'Prerequisites?', r'Prerequisite\(s\)')
_BENEFIT_NAMES = (r'Benefits?\s*\(s\)', r'Benefits?', r'Benefit\(s\)')


def effect_text(category: str, title: str, content: str) -> str:
    """The part of an option's text that says what it does, cleaned for embedding.

    Stat lines (school, components, price, aura, prerequisites) are left out:
    they are noise for a "what does it do" search and are facets instead.
    """
    if category == "Feats" or category in CLASS_OPTION_CATEGORIES and "**Benefit" in content:
        # flavor line, Benefit, Special
        lead = content.split("**", 1)[0]
        parts = [_strip_toc(lead)]
        benefit = bold_field(content, *_BENEFIT_NAMES)
        if benefit:
            parts.append(benefit)
        special = bold_field(content, "Special")
        if special:
            parts.append(special)
        if benefit:
            return clean("\n\n".join(p for p in parts if p.strip()))
    if category == "Spells":
        block = _block_after(content, "DESCRIPTION", [])
        if block:
            return clean(block)
    if category in ITEM_SUBKINDS or category == "Wondrous Items":
        block = _block_after(content, "DESCRIPTION", ["CONSTRUCTION REQUIREMENTS", "CONSTRUCTION", "DESTRUCTION"])
        if block:
            return clean(block)
    if category == "Archetypes":
        return clean(archetype_summary(content))
    if category == "Traits":
        lead = content.split("**", 1)[0]
        benefit = bold_field(content, *_BENEFIT_NAMES)
        drawback = bold_field(content, r'Drawbacks?')
        parts = [_strip_toc(lead), benefit or "", drawback or ""]
        if benefit or drawback:
            return clean("\n\n".join(p for p in parts if p.strip()))
    return clean(_strip_toc(content))


_JUNK_LINE_RE = re.compile(
    r'^(Contents|---+|Source\s+\S+.*|.*Table of Contents|.*Support this site.*|.*Get this book.*|[!\s]+)$')


def _strip_toc(content: str) -> str:
    """Drop headings, 'Contents' lists of in-page links, source lines and ad text."""
    lines = []
    for line in content.split('\n'):
        s = line.strip()
        if s.startswith('#') or _JUNK_LINE_RE.match(s) or re.match(r'^[*+-]\s*\[[^\]]*\]\(#[^)]*\)\s*$', s):
            continue
        lines.append(line)
    return '\n'.join(lines)


def archetype_summary(content: str) -> str:
    """An archetype's lead paragraph plus the first sentence of each altered feature."""
    body = _strip_toc(content)
    paras = [p.strip() for p in re.split(r'\n\s*\n', body) if p.strip()]
    out: list[str] = []
    lead_done = False
    for p in paras:
        if p.startswith('#'):
            # a feature heading: keep its text for the next paragraph
            out.append(p.lstrip('#').strip())
            continue
        if not lead_done:
            out.append(p)
            if not p.startswith('**'):
                lead_done = True
            continue
        m = re.match(r'\*\*([^*]+)\*\*\s*:?\s*(.*)', p, re.S)
        if m:
            sentence = re.split(r'(?<=[.!?])\s', m.group(2).strip(), maxsplit=1)[0]
            out.append(f"{m.group(1).strip()}: {sentence}")
        elif out and not out[-1].endswith('.'):
            # body of a heading-introduced feature
            out[-1] = out[-1] + ": " + re.split(r'(?<=[.!?])\s', p, maxsplit=1)[0]
    return "\n".join(out)


def first_sentence(text: str, max_chars: int = 160, min_chars: int = 0) -> str:
    """The first sentence of `text`, capped at `max_chars`.

    With `min_chars`, further sentences are added while the result is shorter
    than that: "Choose one type of weapon." alone says nothing about Weapon
    Focus, so the sentence after it is kept too.
    """
    text = re.sub(r'\s+', ' ', text).strip()
    out = ""
    rest = text
    while rest:
        m = re.match(r'(.+?[.!?])(?:\s+|$)(.*)', rest, re.S)
        sentence, rest = (m.group(1), m.group(2)) if m else (rest, "")
        out = f"{out} {sentence}".strip()
        if len(out) >= min_chars:
            break
    if len(out) > max_chars:
        out = out[:max_chars - 1].rsplit(' ', 1)[0] + '…'
    return out


SUMMARY_MIN_CHARS = 60

# "This ability can only be placed on melee weapons." / "Requirement: This
# special ability can be placed only on composite bows." open many weapon and
# armor special abilities and say nothing about what the ability does.
_PLACEMENT_RE = re.compile(
    r"^(?:(?:Requirements?|Restrictions?):?\s+)?(?:This|The [\w'’ -]{1,40}?) (?:special )?(?:weapon |armor )?"
    r"(?:ability|property|enhancement) (?:can|may|cannot|can't) (?:only )?be (?:placed|added|put|applied)\b[^.]*\.\s*"
    r"(?:Only [^.]*\.\s*)?", re.I)


def summary_text(category: str, content: str, effect: str) -> str:
    """The one line the builder browses: what the option does.

    Leads with the Benefit for feats, class options and traits, because the
    effect text's first sentence is usually the flavor line ("Your quick
    ranged attacks make you difficult to locate" says nothing about Expert
    Sniper's -10). Items skip the "can only be placed on..." restriction that
    opens many weapon and armor special abilities. Everything else, and any
    option without a Benefit field, gets the effect text's opening sentence(s).
    """
    if category == "Feats" or category in CLASS_OPTION_CATEGORIES or category == "Traits":
        field = bold_field(content, *_BENEFIT_NAMES)
        if not field and category == "Traits":
            field = bold_field(content, r'Drawbacks?')
        if field:
            return first_sentence(clean(field), min_chars=SUMMARY_MIN_CHARS)
    text = effect
    if category in ITEM_SUBKINDS or category == "Wondrous Items":
        text = text.strip()
        while True:
            stripped = _PLACEMENT_RE.sub('', text, count=1)
            if stripped == text:
                break
            text = stripped
        text = text or effect
    return first_sentence(text, min_chars=SUMMARY_MIN_CHARS)


def spell_levels(content: str) -> dict[str, int]:
    """Class -> spell level from a spell's `**Level**` line ("sorcerer/wizard 3, bard 2")."""
    m = re.search(r'\*\*Level\*\*\s*(.+)', content)
    if not m:
        return {}
    line = clean(m.group(1)).split(';')[0]
    levels: dict[str, int] = {}
    for part in line.split(','):
        part = re.sub(r'\([^)]*\)', '', part).strip()
        mm = re.match(r'(.+?)\s+(\d)$', part)
        if not mm:
            continue
        for cls in mm.group(1).split('/'):
            cls = cls.strip().lower()
            if cls == "summoner (unchained)":
                cls = "unchained summoner"
            if cls and len(cls) < 30:
                levels.setdefault(cls, int(mm.group(2)))
    return levels


_ORDINAL = r'(\d+)(?:st|nd|rd|th)'


def parse_prerequisites(text: str | None) -> dict:
    """Numbers a prerequisite line names: BAB, character level, caster level, class levels."""
    out: dict = {}
    if not text:
        return out
    t = clean(text)
    m = re.search(r'base attack bonus\s*\+?(\d+)', t, re.I)
    if m:
        out["min_bab"] = int(m.group(1))
    m = re.search(r'character level\s*' + _ORDINAL, t, re.I) or re.search(_ORDINAL + r'[- ]level character', t, re.I)
    if m:
        out["min_char_level"] = int(m.group(1))
    m = re.search(r'caster level\s*' + _ORDINAL, t, re.I)
    if m:
        out["min_caster_level"] = int(m.group(1))
    class_levels = {}
    for cm in re.finditer(r'([A-Za-z][a-z]+(?: [a-z]+)?) level\s*' + _ORDINAL, t):
        name = cm.group(1).lower()
        if name in ("character", "caster", "class", "effective", "druid level"):
            continue
        class_levels[name.split()[-1]] = int(cm.group(2))
    if class_levels:
        out["class_levels"] = class_levels
    return out


def min_level_from_text(text: str) -> int | None:
    """The level an ability or option first becomes available, from its text."""
    t = clean(text)
    for pat in (r'must be at least\s+' + _ORDINAL + r' level', r'\bAt\s+' + _ORDINAL + r' level',
                r'\b' + _ORDINAL + r'[- ]level\b', r'\blevel\s*' + _ORDINAL):
        m = re.search(pat, t, re.I)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 20:
                return n
    return None


def parse_price_gp(content: str) -> int | None:
    """The gp price on an item's `**Price**` or `**Cost**` line; None when it varies or is a bonus."""
    m = re.search(r'\*\*(?:Price|Cost)\*\*\s*:?\s*\+?([\d,]+(?:\.\d+)?)\s*gp', content)
    if not m:
        return None
    try:
        return int(float(m.group(1).replace(',', '')))
    except ValueError:
        return None


_SLOT_RE = re.compile(r'\*\*Slot\*\*\s*:?\s*([^;*\n]+)')
ITEM_SLOTS = ("belt", "body", "chest", "eyes", "feet", "hands", "head", "headband", "neck",
              "shoulders", "wrists", "ring", "armor", "shield", "none")


def item_slot(content: str) -> str | None:
    """A wondrous item's body slot ("none" for slotless), or None if unparsable."""
    m = _SLOT_RE.search(content)
    if not m:
        return None
    words = clean(m.group(1)).strip().lower().split()
    return words[0] if words and words[0] in ITEM_SLOTS else None


_TITLE_PAREN_RE = re.compile(r'\(([^()]*)\)\s*$')


def archetype_class(url: str) -> str | None:
    """The class an archetype belongs to, from its URL folder."""
    m = re.search(r'/classes/[^/]+-classes/([^/]+)/', url)
    if m:
        name = m.group(1)
        if name.endswith("-unchained"):
            return "unchained " + name[:-len("-unchained")]
        return name.replace("-", " ")
    m = re.search(r'/occult-classes/([^/]+)/', url)
    if m:
        return m.group(1).replace("-", " ")
    return None


def class_feature_class(title: str, source_name: str, url: str) -> tuple[str | None, bool]:
    """(class, is_prestige) for a section of the Classes category."""
    m = re.match(r'(Prestige )?Class: (.+)$', source_name or "")
    if m:
        name = re.sub(r'\s*\([^)]*\)\s*$', '', m.group(2)).strip().lower()
        return name, bool(m.group(1))
    # option lists published under Classes: "Kineticist Utility Wild Talents"
    first = (source_name or "").split()[0].lower() if source_name else None
    if first in ("witch's",):
        first = "witch"
    return first, False


def feat_folder(url: str) -> str | None:
    m = re.search(r'/feats/([^/]+)/', url)
    return m.group(1) if m else None


def feat_types(anchor_heading: str | None, title: str) -> list[str]:
    """Feat type tags from the H1: "Expert Sniper (Combat)" -> ["combat"]."""
    head = re.sub(r'^#+\s*', '', anchor_heading or title)
    m = _TITLE_PAREN_RE.search(clean(head))
    if not m:
        return []
    return [t.strip().lower() for t in m.group(1).split(',') if t.strip()]


def racial_trait_race(title: str, source_name: str) -> str | None:
    m = re.match(r'Race: (.+)$', source_name or "")
    if m:
        return _singular_race(m.group(1))
    m = re.search(r'\(([^()]+?) Alternate Racial Trait\)', title)
    return _singular_race(m.group(1)) if m else None


_RACE_PLURALS = {"dwarves": "dwarf", "elves": "elf", "half-elves": "half-elf", "halflings": "halfling",
                 "gnomes": "gnome", "humans": "human", "half-orcs": "half-orc"}


def _singular_race(name: str) -> str:
    n = re.sub(r'\s*\([\d/]+ RP\)', '', name, flags=re.I).strip().lower()
    if n in _RACE_PLURALS:
        return _RACE_PLURALS[n]
    if n.endswith("ves"):
        return n[:-3] + "f"
    if n.endswith("s") and not n.endswith("ss"):
        return n[:-1]
    return n


@dataclass
class OptionRecord:
    id: str                       # section unique id
    title: str
    kind: str
    category: str
    url: str
    subkind: str | None = None
    classes: list[str] = field(default_factory=list)
    class_levels: dict[str, int] = field(default_factory=dict)  # spells: spell level; others: class level
    min_level: int | None = None   # character level it becomes available, when parsable
    race: str | None = None
    prerequisites: str | None = None
    prereq_facets: dict = field(default_factory=dict)
    price_gp: int | None = None
    summary: str = ""
    effect: str = ""
    feat_types: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


_TRAIT_FOLDER_RE = re.compile(r'/traits/([^/]+)-traits?/|/traits/(drawbacks)/')


def option_record(uid: str, section: dict) -> OptionRecord | None:
    """Build the option record for a section, or None when it is not a pickable option."""
    category = section.get("category")
    kind = CATEGORY_KINDS.get(category)
    if kind is None:
        return None
    # class feature titles can carry markup: "Swift Tracker ([Ex](...)) (Ranger)", "**Wild Shape (Su)**"
    title = re.sub(r'\s+', ' ', clean(section["title"]))
    content = section.get("content", "")
    url = section.get("source_file") or uid.split("::", 1)[0]
    rec = OptionRecord(id=uid, title=title, kind=kind, category=category, url=url)

    if category == "Feats":
        folder = feat_folder(url)
        if folder in EXCLUDED_FEAT_FOLDERS:
            return None
        rec.subkind = folder.replace("-feats", "") if folder else None
        rec.feat_types = feat_types(section.get("anchor_heading"), title)
        rec.prerequisites = _clean_or_none(bold_field(content, *_PREREQ_NAMES))
    elif category == "Spells":
        rec.class_levels = spell_levels(content)
        rec.classes = sorted(rec.class_levels)
        unlocks = [spell_unlock_level(c, l) for c, l in rec.class_levels.items()]
        unlocks = [u for u in unlocks if u is not None]
        rec.min_level = min(unlocks) if unlocks else None
        m = re.search(r'\*\*School\*\*\s*(.+?)(?:;|\n)', content)
        if m:
            rec.subkind = clean(m.group(1)).split()[0].lower() if clean(m.group(1)) else None
    elif category == "Archetypes":
        cls = archetype_class(url)
        rec.classes = [cls] if cls else []
    elif category in CLASS_OPTION_CATEGORIES:
        rec.classes = list(CLASS_OPTION_CATEGORIES[category])
        rec.subkind = category.lower().replace(" ", "_")
        rec.prerequisites = _clean_or_none(bold_field(content, *_PREREQ_NAMES))
        rec.min_level = min_level_from_text(rec.prerequisites or "") or _option_level(content)
    elif category == "Classes":
        if _SKIPPED_CLASS_FEATURE_RE.match(title):
            return None
        cls, prestige = class_feature_class(title, section.get("source_name", ""), url)
        rec.classes = [cls] if cls else []
        rec.subkind = "prestige" if prestige else ("overview" if "(Class Overview)" in title else None)
        rec.min_level = min_level_from_text(content[:600])
        if cls and rec.min_level:
            rec.class_levels = {cls: rec.min_level}
    elif category == "Traits":
        m = _TRAIT_FOLDER_RE.search(url)
        rec.subkind = (m.group(1) or "drawback") if m else None
        head = clean(re.sub(r'^#+\s*', '', section.get("anchor_heading") or ""))
        pm = _TITLE_PAREN_RE.search(head)
        if pm:
            rec.prerequisites = pm.group(1)
            if rec.subkind == "race":
                rec.race = _singular_race(pm.group(1).split(',')[0])
        req = bold_field(content, r'Requirements?', *_PREREQ_NAMES)
        if req:
            rec.prerequisites = "; ".join(p for p in (rec.prerequisites, clean(req)) if p)
    elif category == "Races":
        m = re.match(r'Race: (.+)$', section.get("source_name") or "")
        rec.race = _singular_race(m.group(1)) if m else None
    elif category == "Alternate Racial Traits":
        rec.race = racial_trait_race(title, section.get("source_name", ""))
    elif kind == "item":
        rec.subkind = ITEM_SUBKINDS.get(category)
        if category == "Wondrous Items":
            rec.subkind = item_slot(content) or "wondrous"
        rec.price_gp = parse_price_gp(content)

    if rec.prerequisites:
        rec.prereq_facets = parse_prerequisites(rec.prerequisites)
        pf = rec.prereq_facets
        if rec.min_level is None:
            rec.min_level = pf.get("min_char_level") or pf.get("min_bab") or (
                min(pf["class_levels"].values()) if pf.get("class_levels") else None)

    rec.effect = effect_text(category, title, content)
    rec.summary = summary_text(category, content, rec.effect)
    return rec


def _option_level(content: str) -> int | None:
    m = re.search(r'must be at least\s+' + _ORDINAL + r' level', clean(content[:1500]), re.I)
    return int(m.group(1)) if m else None


def _clean_or_none(text: str | None) -> str | None:
    return clean(text) if text else None
