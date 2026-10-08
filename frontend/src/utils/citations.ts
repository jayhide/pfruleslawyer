import type { SourceInfo } from '../types';

// Matches the judge's citation markers: [S3], [S2, S5], [S2,S5], [S1, 4].
const CITATION_RE = /\[S(\d+)((?:\s*,\s*S?\d+)*)\]/g;

export const CITE_HREF_PREFIX = '#cite-';

/**
 * Rewrite [Sn] markers as markdown links with a `#cite-n` href, so the
 * markdown renderer can hand each one to a citation component. Everything
 * else in the text is left as written.
 */
export function linkCitations(markdown: string): string {
  return markdown.replace(CITATION_RE, (_match, first: string, rest: string) => {
    const numbers = [first, ...(rest.match(/\d+/g) ?? [])];
    return numbers.map((n) => `[${n}](${CITE_HREF_PREFIX}${n})`).join('');
  });
}

/** The source number a rendered link stands for, or null for ordinary links. */
export function citedNumber(href: string | undefined): number | null {
  if (!href || !href.startsWith(CITE_HREF_PREFIX)) return null;
  const n = Number(href.slice(CITE_HREF_PREFIX.length));
  return Number.isInteger(n) && n > 0 ? n : null;
}

/** Index sources by their SOURCE number. */
export function sourcesByNumber(sources: SourceInfo[] | undefined): Map<number, SourceInfo> {
  const map = new Map<number, SourceInfo>();
  for (const s of sources ?? []) {
    if (s.n != null) map.set(s.n, s);
  }
  return map;
}
