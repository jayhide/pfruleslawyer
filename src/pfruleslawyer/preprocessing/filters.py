"""Content-based filters applied to the pages a config entry matches.

URL patterns cannot tell a Paizo monster from a third-party one, or a
statblock page from the category page above it, so an entry can ask for
these checks with ``first_party_only`` and ``require_statblock``. They run
over the cached HTML and markdown in ``get_urls_to_process()``.
"""

import re

COPYRIGHT_MARKER = "Section 15: Copyright Notice"
# The copyright block is the last thing in the article; any of these follows it.
_COPYRIGHT_END_MARKERS = ('<!--div style="clear:both"', 'article-edit-link', 'right-sidebar')
_COPYRIGHT_WINDOW = 6000
_TAG_RE = re.compile(r'<[^>]+>')
_BREADCRUMB_RE = re.compile(r'<a[^>]*class="[^"]*bread-parent[^"]*"[^>]*>(.*?)</a>', re.S)
_TITLE_RE = re.compile(r'<title>(.*?)</title>', re.S)


def copyright_text(html: str) -> str | None:
    """The text of the page's Section 15 copyright block, or None if absent.

    The marker can also appear in a table of contents, so the last occurrence
    is used, and the block runs to the first end-of-article marker.
    """
    start = html.rfind(COPYRIGHT_MARKER)
    if start < 0:
        return None
    rest = html[start:start + _COPYRIGHT_WINDOW]
    end = min((i for i in (rest.find(m) for m in _COPYRIGHT_END_MARKERS) if i >= 0), default=len(rest))
    return _TAG_RE.sub(' ', rest[:end])


def is_third_party_html(html: str) -> bool:
    """True when a cached d20pfsrd page is third-party (non-Paizo) content.

    Mirrors pfscraper's detection: "3pp" in the page title or a breadcrumb, or
    a Section 15 copyright block that names no Paizo product. Pages with no
    copyright block at all (the core Bestiary entries) count as first-party.
    """
    title = _TITLE_RE.search(html)
    if title and '3pp' in title.group(1).lower():
        return True
    for crumb in _BREADCRUMB_RE.findall(html):
        if '3pp' in crumb.lower():
            return True
    text = copyright_text(html)
    return text is not None and 'Paizo' not in text
