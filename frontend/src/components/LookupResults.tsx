import { useState } from 'react';
import type { ReactNode } from 'react';
import type { LookupResultInfo, SnippetInfo } from '../types';

interface LookupResultsProps {
  results: LookupResultInfo[];
  searchMs?: number;
}

function ExternalIcon() {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className="w-3 h-3 flex-shrink-0"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M13.5 6H5.25A2.25 2.25 0 003 8.25v10.5A2.25 2.25 0 005.25 21h10.5A2.25 2.25 0 0018 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25"
      />
    </svg>
  );
}

function Chevron({ open }: { open: boolean }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={`w-4 h-4 transition-transform ${open ? 'rotate-90' : ''}`}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M8.25 4.5l7.5 7.5-7.5 7.5" />
    </svg>
  );
}

/**
 * The snippet text with its highlights marked. `highlights` are
 * [start, end] character spans into `text`, in order and non-overlapping:
 * the query's terms (a light wash), or, when Haiku quoted the passage, the
 * key phrases it marked as answering the question (a stronger mark).
 */
function SnippetText({ snippet }: { snippet: SnippetInfo }) {
  const { text, highlights } = snippet;
  const answer = snippet.highlight_kind === 'answer';
  const markClass = answer
    ? 'bg-amber-200 text-inherit rounded px-0.5 font-medium'
    : 'bg-yellow-100 text-inherit rounded px-0.5';
  const parts: ReactNode[] = [];
  let pos = 0;
  highlights.forEach(([start, end], i) => {
    if (start < pos || end > text.length) return; // malformed span: skip
    if (start > pos) parts.push(text.slice(pos, start));
    parts.push(
      <mark key={i} className={markClass} title={answer ? 'Haiku marked this as the part that answers the question' : undefined}>
        {text.slice(start, end)}
      </mark>
    );
    pos = end;
  });
  if (pos < text.length) parts.push(text.slice(pos));

  return (
    <p className="whitespace-pre-wrap text-sm text-gray-800 leading-relaxed">
      {snippet.truncated_start && <span className="text-gray-400">… </span>}
      {parts}
      {snippet.truncated_end && <span className="text-gray-400"> …</span>}
    </p>
  );
}

/** Which of Jev's two questions the section answered, when Jev ranked it. */
function relevanceLabel(result: LookupResultInfo): string | null {
  const answers = result.jev_answers ?? null;
  const defines = result.jev_defines ?? null;
  if (answers == null && defines == null) return null;
  const a = answers ?? 0;
  const d = defines ?? 0;
  if (Math.max(a, d) < 0.5) return null;
  return a >= d ? 'answers the question' : 'defines a term';
}

function LookupCard({ result }: { result: LookupResultInfo }) {
  const [open, setOpen] = useState(result.primary);
  const { snippet } = result;
  const hasSnippet = snippet.text.length > 0;
  const label = relevanceLabel(result);

  return (
    <li
      className={`rounded-xl border bg-white px-4 py-3 ${
        result.primary ? 'border-primary-200' : 'border-gray-200'
      }`}
    >
      <div className="flex items-start gap-2">
        <span className="mt-0.5 text-xs font-medium text-primary-700 bg-primary-50 border border-primary-200 rounded px-1">
          {result.n}
        </span>
        <div className="flex-1 min-w-0">
          <a
            href={result.url}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-primary-700 hover:text-primary-900 hover:underline inline-flex items-center gap-1"
          >
            <span>
              {result.title}
              {snippet.heading && <span className="text-gray-500 font-normal"> › {snippet.heading}</span>}
            </span>
            <ExternalIcon />
          </a>
          <div className="text-xs text-gray-500 mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1">
            <span>{result.name}</span>
            {result.category && (
              <span className="rounded-full bg-gray-100 px-2 py-0.5 text-gray-600">{result.category}</span>
            )}
            {label && (
              <span className="rounded-full bg-green-50 border border-green-200 px-2 py-0.5 text-green-700">
                {label}
              </span>
            )}
            {snippet.whole_section && open && (
              <span className="text-gray-400">whole section</span>
            )}
            {snippet.extracted && open && (
              <span
                className="rounded-full bg-amber-50 border border-amber-200 px-2 py-0.5 text-amber-700"
                title="Verbatim quotes chosen by Claude Haiku and checked against the rules text"
              >
                {snippet.highlight_kind === 'answer' ? 'quoted by Haiku, answer marked' : 'quoted by Haiku'}
              </span>
            )}
          </div>
        </div>
        {hasSnippet && (
          <button
            onClick={() => setOpen(!open)}
            className="text-gray-400 hover:text-gray-700 flex-shrink-0"
            aria-label={open ? 'Hide passage' : 'Show passage'}
            aria-expanded={open}
          >
            <Chevron open={open} />
          </button>
        )}
      </div>
      {open && hasSnippet && (
        <div className="mt-2 pl-7">
          <SnippetText snippet={snippet} />
        </div>
      )}
    </li>
  );
}

/**
 * Lookup results: the ranked rules sections with the passage most relevant
 * to the question, for readers who make the ruling themselves. Results
 * near the top score start expanded; the rest show their passage on click.
 */
export function LookupResults({ results, searchMs }: LookupResultsProps) {
  if (results.length === 0) {
    return (
      <div className="flex justify-start mb-4">
        <div className="text-sm text-gray-500">No matching rules sections found.</div>
      </div>
    );
  }
  return (
    <div className="mb-6">
      <ol className="space-y-2">
        {results.map((result) => (
          <LookupCard key={result.n ?? result.url} result={result} />
        ))}
      </ol>
      <p className="text-xs text-gray-400 mt-2">
        Matching sections, best first. No ruling was made.
        {searchMs != null && ` Search took ${(searchMs / 1000).toFixed(1)}s.`}
      </p>
    </div>
  );
}
