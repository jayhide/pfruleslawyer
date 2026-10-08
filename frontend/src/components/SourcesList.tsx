import { useState } from 'react';
import type { SourceInfo } from '../types';

interface SourcesListProps {
  sources: SourceInfo[];
  citations?: SourceInfo[];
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

function SourceLink({ source, numbered }: { source: SourceInfo; numbered: boolean }) {
  return (
    <a
      href={source.url}
      target="_blank"
      rel="noopener noreferrer"
      className="text-primary-600 hover:text-primary-800 hover:underline inline-flex items-center gap-1"
    >
      {numbered && source.n != null && (
        <span className="text-xs font-medium text-primary-700 bg-primary-50 border border-primary-200 rounded px-1">
          {source.n}
        </span>
      )}
      <span>
        {source.title}
        {source.heading && <span className="text-gray-500"> › {source.heading}</span>}
      </span>
      <span className="text-gray-400 text-xs">({source.name})</span>
      <ExternalIcon />
    </a>
  );
}

/**
 * Sources behind an answer. The sections the ruling cites are listed up
 * front with their [Sn] numbers; everything else the judge retrieved sits
 * behind a collapsed toggle.
 */
export function SourcesList({ sources, citations = [] }: SourcesListProps) {
  const [expanded, setExpanded] = useState(false);

  if (sources.length === 0 && citations.length === 0) {
    return null;
  }

  const citedNumbers = new Set(citations.map((c) => c.n));
  const others = citations.length > 0 ? sources.filter((s) => !citedNumbers.has(s.n)) : sources;

  return (
    <div className="mt-3 pt-3 border-t border-gray-200 text-sm">
      {citations.length > 0 && (
        <>
          <div className="text-gray-500 mb-1">Cited in this ruling</div>
          <ul className="space-y-1 mb-2">
            {citations.map((source) => (
              <li key={source.n ?? source.url}>
                <SourceLink source={source} numbered />
              </li>
            ))}
          </ul>
        </>
      )}
      {others.length > 0 && (
        <>
          <button
            onClick={() => setExpanded(!expanded)}
            className="text-gray-500 flex items-center gap-1 hover:text-gray-700"
          >
            <Chevron open={expanded} />
            {citations.length > 0
              ? `${others.length} other retrieved section${others.length !== 1 ? 's' : ''}`
              : `${others.length} source${others.length !== 1 ? 's' : ''}`}
          </button>
          {expanded && (
            <ul className="mt-2 space-y-1">
              {others.map((source, i) => (
                <li key={source.n ?? `${source.url}-${i}`}>
                  <SourceLink source={source} numbered={source.n != null} />
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
