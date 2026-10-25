import { useState } from 'react';
import type { CiteResponse, CitedSourceInfo, QuoteInfo, SourceInfo } from '../types';

interface CiteResultsProps {
  response: CiteResponse;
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

/** The quote text with its key phrase (the words the question turns on) in bold. */
function QuoteText({ text, span }: { text: string; span: [number, number] | null }) {
  if (!span || span[0] < 0 || span[1] > text.length || span[0] >= span[1]) return <>{text}</>;
  return (
    <>
      {text.slice(0, span[0])}
      <strong className="font-semibold text-gray-900 bg-amber-100 rounded px-0.5">{text.slice(span[0], span[1])}</strong>
      {text.slice(span[1])}
    </>
  );
}

/**
 * One verbatim quote: the lawyer's label of what it covers, then the rules
 * text as it appears in the section with the key phrase in bold, and a
 * deep link to the sub-heading it sits under when that differs from the
 * card's own link.
 */
function Quote({ quote, cardHeading }: { quote: QuoteInfo; cardHeading: string | null | undefined }) {
  const ownHeading = quote.heading && quote.heading !== cardHeading;
  return (
    <li>
      {(quote.about || ownHeading) && (
        <div className="text-xs text-gray-500 mb-1 flex flex-wrap items-center gap-x-2">
          {quote.about && <span>{quote.about}</span>}
          {ownHeading && (
            <a
              href={quote.url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-primary-600 hover:text-primary-800 hover:underline"
            >
              › {quote.heading}
              <ExternalIcon />
            </a>
          )}
        </div>
      )}
      <blockquote className="border-l-2 border-amber-300 bg-amber-50/50 pl-3 pr-2 py-1.5 rounded-r text-sm text-gray-800 leading-relaxed whitespace-pre-wrap">
        <QuoteText text={quote.text} span={quote.key} />
      </blockquote>
    </li>
  );
}

function CiteCard({ source }: { source: CitedSourceInfo }) {
  return (
    <li className="rounded-xl border border-primary-200 bg-white px-4 py-3">
      <div className="flex items-start gap-2">
        <span className="mt-0.5 text-xs font-medium text-primary-700 bg-primary-50 border border-primary-200 rounded px-1">
          {source.n}
        </span>
        <div className="flex-1 min-w-0">
          <a
            href={source.url}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-primary-700 hover:text-primary-900 hover:underline inline-flex items-center gap-1"
          >
            <span>
              {source.title}
              {source.heading && <span className="text-gray-500 font-normal"> › {source.heading}</span>}
            </span>
            <ExternalIcon />
          </a>
          <div className="text-xs text-gray-500 mt-0.5">{source.name}</div>
        </div>
      </div>
      <ul className="mt-2 pl-7 space-y-3">
        {source.quotes.map((quote, i) => (
          <Quote key={i} quote={quote} cardHeading={source.heading} />
        ))}
      </ul>
    </li>
  );
}

/** The sections the lawyer read but did not quote, behind a toggle. */
function OtherSources({ sources, cited }: { sources: SourceInfo[]; cited: CitedSourceInfo[] }) {
  const [open, setOpen] = useState(false);
  const citedNumbers = new Set(cited.map((c) => c.n));
  const others = sources.filter((s) => !citedNumbers.has(s.n));
  if (others.length === 0) return null;
  return (
    <div className="mt-3 text-sm">
      <button onClick={() => setOpen(!open)} className="text-gray-500 flex items-center gap-1 hover:text-gray-700">
        <Chevron open={open} />
        {others.length} other section{others.length !== 1 ? 's' : ''} read but not quoted
      </button>
      {open && (
        <ul className="mt-2 space-y-1">
          {others.map((source, i) => (
            <li key={source.n ?? `${source.url}-${i}`}>
              <a
                href={source.url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-primary-600 hover:text-primary-800 hover:underline inline-flex items-center gap-1"
              >
                {source.n != null && (
                  <span className="text-xs font-medium text-primary-700 bg-primary-50 border border-primary-200 rounded px-1">
                    {source.n}
                  </span>
                )}
                <span>{source.title}</span>
                <span className="text-gray-400 text-xs">({source.name})</span>
                <ExternalIcon />
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * Cite-mode results: the rules text the lawyer found for the question,
 * quoted verbatim and grouped by section, most relevant first. The reader
 * makes the ruling. Every quote was checked against the section on the
 * server; quotes that were not verbatim were dropped and are only counted.
 */
export function CiteResults({ response }: CiteResultsProps) {
  const { citations, missing, dropped, unparsed, raw, sources, elapsed_ms } = response;
  const quoteCount = citations.reduce((n, c) => n + c.quotes.length, 0);

  if (unparsed) {
    return (
      <div className="flex justify-start mb-4">
        <div className="max-w-[85%] bg-white border border-gray-200 rounded-2xl rounded-bl-md px-4 py-3 shadow-sm text-sm">
          <p className="text-gray-700 mb-2">The lawyer gave no citations. Its final message was:</p>
          <p className="whitespace-pre-wrap text-gray-600">{raw.trim()}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="mb-6">
      {citations.length === 0 ? (
        <p className="text-sm text-gray-500 mb-2">No rules text was found for this question.</p>
      ) : (
        <ol className="space-y-2">
          {citations.map((source) => (
            <CiteCard key={source.n ?? source.url} source={source} />
          ))}
        </ol>
      )}
      {missing.length > 0 && (
        <ul className="mt-3 space-y-1 text-sm text-gray-600">
          {missing.map((note, i) => (
            <li key={i} className="flex items-start gap-2">
              <span className="text-gray-400">Not found:</span>
              <span>{note}</span>
            </li>
          ))}
        </ul>
      )}
      <OtherSources sources={sources} cited={citations} />
      <p className="text-xs text-gray-400 mt-2">
        {quoteCount} verbatim quote{quoteCount !== 1 ? 's' : ''} from {citations.length} section
        {citations.length !== 1 ? 's' : ''}, most relevant first. No ruling was made.
        {dropped > 0 && ` ${dropped} quote${dropped !== 1 ? 's' : ''} dropped as not verbatim.`}
        {` Took ${(elapsed_ms / 1000).toFixed(1)}s.`}
      </p>
    </div>
  );
}
