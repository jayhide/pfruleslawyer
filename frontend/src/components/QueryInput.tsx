import { useState, useRef, useEffect } from 'react';
import type { KeyboardEvent } from 'react';
import type { QueryMode } from '../types';

interface QueryInputProps {
  onSubmit: (question: string) => void;
  isLoading: boolean;
  onAbort?: () => void;
  mode?: QueryMode; // ruling (ask the lawyer) or cite (verbatim quotes, no ruling)
  onModeChange?: (mode: QueryMode) => void;
  // The question the next message would follow up on (the one that started
  // the current conversation), or null when there is nothing to follow up.
  followUpSubject?: string | null;
  // Whether the user has detached the next question from that conversation
  detached?: boolean;
  onDetach?: () => void;
}

const MODES: { value: QueryMode; label: string; title: string }[] = [
  { value: 'ruling', label: 'Ruling', title: 'The lawyer reads the rules and answers' },
  { value: 'cite', label: 'Cite', title: 'The lawyer researches the question and quotes the rules verbatim, no ruling' },
  { value: 'build', label: 'Build', title: 'Describe a character goal; get the options that serve it and proposed builds' },
];

const DESCRIPTIONS: Record<QueryMode, string> = {
  ruling: 'The lawyer reads the rules and gives a ruling with citations.',
  cite: 'The lawyer searches and reads the rules, then quotes the relevant text verbatim. You make the call.',
  lookup: 'Matching rules sections with the most relevant passage.',
  build: 'Describe what your character should do. The builder surveys the options and proposes builds (one to two minutes).',
};

const PLACEHOLDERS: Record<QueryMode, string> = {
  ruling: 'Ask a rules question...',
  cite: 'Ask a rules question to get the relevant quotes...',
  lookup: 'Ask a rules question...',
  build: 'Describe a character goal, e.g. "a halfling who snipes from the shadows"...',
};

function ModeSwitch({ mode, onChange }: { mode: QueryMode; onChange: (mode: QueryMode) => void }) {
  return (
    <div role="radiogroup" aria-label="Answer mode" className="inline-flex rounded-lg border border-gray-200 bg-gray-50 p-0.5 text-xs">
      {MODES.map((m) => (
        <button
          key={m.value}
          type="button"
          role="radio"
          aria-checked={mode === m.value}
          title={m.title}
          onClick={() => onChange(m.value)}
          className={`px-3 py-1 rounded-md transition-colors ${
            mode === m.value ? 'bg-white text-gray-900 shadow-sm' : 'text-gray-500 hover:text-gray-700'
          }`}
        >
          {m.label}
        </button>
      ))}
    </div>
  );
}

export function QueryInput({
  onSubmit,
  isLoading,
  onAbort,
  mode = 'ruling',
  onModeChange,
  followUpSubject = null,
  detached = false,
  onDetach,
}: QueryInputProps) {
  const [input, setInput] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Auto-resize textarea
  useEffect(() => {
    const textarea = textareaRef.current;
    if (textarea) {
      textarea.style.height = 'auto';
      textarea.style.height = `${Math.min(textarea.scrollHeight, 200)}px`;
    }
  }, [input]);

  const handleSubmit = () => {
    const trimmed = input.trim();
    if (trimmed && !isLoading) {
      onSubmit(trimmed);
      setInput('');
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const hasConversation = followUpSubject !== null;
  const asksFollowUp = hasConversation && !detached;

  return (
    <div className="border-t border-gray-200 bg-white p-4">
      <div className="flex items-center max-w-4xl mx-auto mb-2 text-sm gap-3">
        <ModeSwitch mode={mode} onChange={(m) => onModeChange?.(m)} />
        <span className="text-gray-600 truncate">{DESCRIPTIONS[mode]}</span>
      </div>
      <div className="flex gap-3 items-end max-w-4xl mx-auto">
        <div className="flex-1 relative">
          {asksFollowUp && (
            <div
              className="inline-flex items-center gap-2 max-w-full mb-2 pl-3 pr-1 py-1 rounded-full bg-primary-50 border border-primary-200 text-xs text-primary-800"
              title="The lawyer keeps its sources and can search for more. Dismiss to start from a fresh search."
            >
              <span className="truncate">
                Following up on <span className="font-medium">{followUpSubject}</span>
              </span>
              <button
                type="button"
                onClick={onDetach}
                aria-label="Ask a new question instead"
                title="Ask a new question instead"
                className="flex-shrink-0 w-5 h-5 inline-flex items-center justify-center rounded-full text-primary-600 hover:bg-primary-100 hover:text-primary-700 transition-colors"
              >
                <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" className="w-3.5 h-3.5">
                  <path d="M6.28 5.22a.75.75 0 00-1.06 1.06L8.94 10l-3.72 3.72a.75.75 0 101.06 1.06L10 11.06l3.72 3.72a.75.75 0 101.06-1.06L11.06 10l3.72-3.72a.75.75 0 00-1.06-1.06L10 8.94 6.28 5.22z" />
                </svg>
              </button>
            </div>
          )}
          <textarea
            ref={textareaRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              asksFollowUp
                ? mode === 'build'
                  ? 'Revise the builds, e.g. "make it a halfling" or "take it to 20"...'
                  : 'Ask a follow-up question...'
                : hasConversation
                  ? 'Ask a new question...'
                  : PLACEHOLDERS[mode]
            }
            disabled={isLoading}
            rows={1}
            className="w-full resize-none rounded-xl border border-gray-300 px-4 py-3 pr-12 text-sm focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent disabled:bg-gray-50 disabled:text-gray-500"
          />
        </div>

        {isLoading ? (
          <button
            onClick={onAbort}
            className="flex-shrink-0 p-3 rounded-xl bg-red-500 text-white hover:bg-red-600 transition-colors"
            aria-label="Stop generation"
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              fill="none"
              viewBox="0 0 24 24"
              strokeWidth={2}
              stroke="currentColor"
              className="w-5 h-5"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M5.25 7.5A2.25 2.25 0 017.5 5.25h9a2.25 2.25 0 012.25 2.25v9a2.25 2.25 0 01-2.25 2.25h-9a2.25 2.25 0 01-2.25-2.25v-9z"
              />
            </svg>
          </button>
        ) : (
          <button
            onClick={handleSubmit}
            disabled={!input.trim()}
            className="flex-shrink-0 p-3 rounded-xl bg-primary-600 text-white hover:bg-primary-700 transition-colors disabled:bg-gray-300 disabled:cursor-not-allowed"
            aria-label="Send message"
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              fill="none"
              viewBox="0 0 24 24"
              strokeWidth={2}
              stroke="currentColor"
              className="w-5 h-5"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M6 12L3.269 3.126A59.768 59.768 0 0121.485 12 59.77 59.77 0 013.27 20.876L5.999 12zm0 0h7.5"
              />
            </svg>
          </button>
        )}
      </div>
      <p className="text-xs text-gray-500 text-center mt-2">
        Press Enter to send, Shift+Enter for new line
      </p>
    </div>
  );
}
