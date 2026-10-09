"""Monster statblock pages: content filters and the ``monster`` processing mode.

d20pfsrd's bestiary (``/bestiary/monster-listings/``) mixes real statblock
pages with category pages ("Devils", "Dragons"), parent pages that hold both
a statblock and a subpage list ("Wolf"), summoned-creature variants, and a
large body of third-party monsters whose URLs look no different from Paizo's.
The helpers here decide, from the cached HTML and markdown, which pages are
first-party statblocks, and build a title-only manifest for each one.

A monster is indexed under the name printed on its statblock ("Nalfeshnee"),
which is what a question would contain, while the page's H1 ("Demon,
Nalfeshnee") stays the anchor heading and is indexed as a second title key.
Other names a question might use ("Nalfeshnee Demon", "Barbazu" for the
bearded devil) go in the section's ``aliases``, which the title index also
answers to.
"""

import re
from dataclasses import dataclass

# Section dividers every statblock has, in order.
STATBLOCK_MARKERS = ("DEFENSE", "OFFENSE", "STATISTICS")

_MD_LINK_RE = re.compile(r'\[([^\]]*)\]\([^)]*\)')
_ANCHOR_ID_RE = re.compile(r'\s*\{#[^}]*\}')
_CR_RE = r'(\d+(?:/\d+)?(?:\s*/\s*MR\s*\d+)?|[—–-])'
# "Nalfeshnee CR 14", "Ettin (CR 6)", "Aeetes' Dragon CR 8 (XP 4,800)"
_NAME_CR_RE = re.compile(r'^(.{1,80}?)\s*\(?\s*CR\s+' + _CR_RE + r'\)?(?:\s|$)')
# A bare "CR 15" on its own line or table cell: the name is the unit before it.
_BARE_CR_RE = re.compile(r'^CR\s+' + _CR_RE + r'(?:\s|$)')
_TYPE_LINE_RE = re.compile(
    r'(?:\b(?:LG|NG|CG|LN|N|CN|LE|NE|CE|Any alignment)\s+)?'
    r'\b(?:Fine|Diminutive|Tiny|Small|Medium|Large|Huge|Gargantuan|Colossal)\s+'
    r'(?:aberration|animal|construct|dragon|fey|humanoid|magical beast|'
    r'monstrous humanoid|ooze|outsider|plant|undead|vermin)\b'
    r'(?:\s*\([^)]*\))?',
    re.IGNORECASE,
)

# A parenthetical that says which form or variant this is, not another name
_QUALIFIER_WORDS = {"form", "variant", "cr"}
_PAREN_RE = re.compile(r'\s*\(([^)]*)\)\s*')

MONSTER_DESCRIPTION = (
    "Monster statblock for {name}{cr}{kind}: armor class, hit points, saves, "
    "speed, attacks, special abilities, ability scores, feats, skills and ecology."
)


@dataclass
class StatblockHeader:
    """What the top of a statblock says about the creature."""

    name: str
    cr: str | None = None
    type_line: str | None = None


def has_statblock(markdown: str) -> bool:
    """True when the page carries a statblock (all three section dividers)."""
    return all(marker in markdown for marker in STATBLOCK_MARKERS)


def _clean_unit(text: str) -> str:
    """Strip links, emphasis, heading marks and anchor ids from a line or cell."""
    text = _MD_LINK_RE.sub(r'\1', text)
    text = _ANCHOR_ID_RE.sub('', text)
    text = text.replace('*', '').replace('#', '')
    return re.sub(r'\s+', ' ', text).strip()


def _header_units(markdown: str, limit: int = 60) -> list[str]:
    """Cleaned lines and table cells between the H1 and the DEFENSE divider.

    Table of contents entries, subpage links and table rules are dropped.
    """
    body = markdown.split('\n# ', 1)[-1] if not markdown.startswith('# ') else markdown[2:]
    lines = body.split('\n')[1:]  # drop the H1 line itself
    units: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped == STATBLOCK_MARKERS[0]:
            break
        if not stripped or stripped == 'Contents':
            continue
        if re.match(r'^[*+-]\s+\[', stripped) or stripped == '**Subpages**':
            continue
        if set(stripped) <= set('|-: '):
            continue
        for cell in line.split('|'):
            unit = _clean_unit(cell)
            if unit:
                units.append(unit)
        if len(units) >= limit:
            break
    return units


def parse_statblock_header(markdown: str) -> StatblockHeader | None:
    """Read the creature's name, CR and type line from the top of a statblock.

    Handles the formats d20pfsrd uses: "Wolf CR 1" on one line, the name and
    "CR 15" on separate lines, "Ettin (CR 6)", a two-cell table row, and a
    sub-heading such as "#### Neh-Thalggu (CR 8)". Returns None when no
    "Name CR x" header is found before the XP line.
    """
    units = _header_units(markdown)
    name = cr = None
    xp_index = None
    previous = None
    for i, unit in enumerate(units):
        if unit.startswith('XP ') or unit == 'XP':
            xp_index = i
            break
        match = _NAME_CR_RE.match(unit)
        if match:
            name, cr = match.group(1), match.group(2)
            break
        match = _BARE_CR_RE.match(unit)
        if match and previous:
            name, cr = previous, match.group(1)
            break
        previous = unit

    if name is None:
        return None
    name = name.strip(' ,;:!*')
    if len(name) < 2:
        return None

    if xp_index is None:
        xp_index = next((i for i, u in enumerate(units) if u.startswith('XP')), i)
    tail = ' '.join(units[xp_index:xp_index + 6])[:600]
    type_match = _TYPE_LINE_RE.search(tail)
    type_line = re.sub(r'\s+', ' ', type_match.group(0)).strip() if type_match else None
    return StatblockHeader(name=name, cr=cr, type_line=type_line)


def split_parenthetical(name: str) -> tuple[str, str | None]:
    """"Bearded Devil (Barbazu)" -> ("Bearded Devil", "Barbazu")."""
    match = _PAREN_RE.search(name)
    if not match:
        return name.strip(), None
    base = (name[:match.start()] + ' ' + name[match.end():]).strip()
    return re.sub(r'\s+', ' ', base), match.group(1).strip() or None


def flip_comma_name(name: str) -> str | None:
    """"Demon, Nalfeshnee" -> "Nalfeshnee Demon"; None unless exactly one comma."""
    parts = [p.strip() for p in name.split(',')]
    if len(parts) != 2 or not all(parts):
        return None
    return f"{parts[1]} {parts[0]}"


def is_alternate_name(paren: str, is_common_word) -> bool:
    """Whether a parenthetical is another name for the creature.

    "(Barbazu)", "(Nemesis Devil)" and "(Killer Whale)" are; "(Hybrid Form)",
    "(Variant Advanced Basilisk)", "(CR 1/2)", "(Cat, Great)" and single
    common words such as "(Giant)" or "(Envy)" are qualifiers.
    """
    if not paren or ',' in paren or re.search(r'\d', paren):
        return False
    words = paren.split()
    if any(word.lower().strip('.') in _QUALIFIER_WORDS for word in words):
        return False
    if len(words) == 1:
        return not is_common_word(words[0])
    return True


def monster_title_and_aliases(h1: str, name: str, is_common_word=None) -> tuple[str, list[str]]:
    """Choose the indexed title and the alternate names for a monster.

    The title is the statblock name, minus a parenthetical that is itself an
    alternate name ("Bearded Devil (Barbazu)" -> "Bearded Devil"). Aliases
    are the other forms a question might use: that parenthetical, the
    comma-flipped H1 and statblock name ("Demon, Nalfeshnee" -> "Nalfeshnee
    Demon"), and either name without its qualifier. The H1 itself is not an
    alias because it is the anchor heading, which is already indexed.
    """
    if is_common_word is None:
        from pfruleslawyer.search.lemmatizer import Lemmatizer
        is_common_word = Lemmatizer().is_known_word

    candidates: list[str] = []
    title = name
    for source in (name, h1):
        base, paren = split_parenthetical(source)
        if paren and is_alternate_name(paren, is_common_word):
            candidates.append(paren)
            if source == name:
                title = base
        candidates.append(base)
        flipped = flip_comma_name(base)
        if flipped:
            candidates.append(flipped)

    seen = {title.lower(), h1.lower()}
    aliases = []
    for candidate in candidates:
        key = candidate.lower()
        if key and key not in seen:
            seen.add(key)
            aliases.append(candidate)
    return title, aliases


def process_markdown_monster(
    content: str,
    source_path: str,
    category: str = "Monsters",
    is_common_word=None,
) -> dict:
    """Build a one-section, title-only manifest for a monster page.

    No LLM call. The section title is the statblock name; the anchor heading
    is the page H1 so the whole page is delivered and the H1 is indexed as a
    second title; ``aliases`` holds the other names the index should answer
    to. Raises ValueError when the page has no statblock.
    """
    from .processor import extract_title_from_markdown, get_source_name

    if not has_statblock(content):
        raise ValueError(f"No statblock found in {source_path}")

    h1, anchor_heading = extract_title_from_markdown(content)
    header = parse_statblock_header(content)
    if header is None:
        header = StatblockHeader(name=h1)
    title, aliases = monster_title_and_aliases(h1, header.name, is_common_word)

    cr = f" (CR {header.cr})" if header.cr else ""
    kind = f", {header.type_line}" if header.type_line else ""
    description = MONSTER_DESCRIPTION.format(name=header.name, cr=cr, kind=kind)

    filename = source_path.rstrip("/").split("/")[-1]
    if not filename.endswith(".md"):
        filename = f"{filename}.md"
    section_id = filename.replace(".md", "").replace("-", "_")

    return {
        "file": filename,
        "source_path": source_path,
        "source_name": get_source_name(source_path),
        "sections": [{
            "id": section_id,
            "title": title,
            "anchor_heading": anchor_heading,
            "description": description,
            "keywords": [],
            "aliases": aliases,
        }],
    }
