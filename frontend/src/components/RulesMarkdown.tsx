import { useMemo } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ComponentProps } from 'react';
import type { SourceInfo } from '../types';
import { linkCitations, citedNumber, sourcesByNumber } from '../utils/citations';

interface RulesMarkdownProps {
  content: string;
  sources?: SourceInfo[];
  className?: string;
}

type AnchorProps = ComponentProps<'a'>;

/**
 * Markdown with the judge's [Sn] citation markers rendered as superscript
 * links to the cited section on d20pfsrd.com.
 */
export function RulesMarkdown({ content, sources, className }: RulesMarkdownProps) {
  const byNumber = useMemo(() => sourcesByNumber(sources), [sources]);

  const components = useMemo(
    () => ({
      a: ({ href, children, ...rest }: AnchorProps) => {
        const n = citedNumber(href);
        if (n === null) {
          return (
            <a href={href} target="_blank" rel="noopener noreferrer" {...rest}>
              {children}
            </a>
          );
        }
        const source = byNumber.get(n);
        const label = source
          ? `${source.title}${source.heading ? ` › ${source.heading}` : ''} (${source.name})`
          : `Source ${n}`;
        return (
          <sup className="mx-px">
            {source ? (
              <a
                href={source.url}
                target="_blank"
                rel="noopener noreferrer"
                title={label}
                className="no-underline font-medium text-primary-700 bg-primary-50 hover:bg-primary-100 border border-primary-200 rounded px-1 py-px"
              >
                {n}
              </a>
            ) : (
              <span title={label} className="text-gray-500 px-1">[{n}]</span>
            )}
          </sup>
        );
      },
    }),
    [byNumber]
  );

  return (
    <div className={className}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {linkCitations(content)}
      </ReactMarkdown>
    </div>
  );
}
