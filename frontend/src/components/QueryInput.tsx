import { useState, useRef, useEffect } from 'react';
import type { KeyboardEvent } from 'react';

interface QueryInputProps {
  onSubmit: (question: string) => void;
  isLoading: boolean;
  onAbort?: () => void;
  canFollowUp?: boolean; // a ruling exists to follow up on
  followUp?: boolean; // next question continues the conversation
  onFollowUpChange?: (followUp: boolean) => void;
}

export function QueryInput({
  onSubmit,
  isLoading,
  onAbort,
  canFollowUp = false,
  followUp = false,
  onFollowUpChange,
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

  const asksFollowUp = canFollowUp && followUp;

  return (
    <div className="border-t border-gray-200 bg-white p-4">
      {canFollowUp && (
        <div className="flex items-center justify-between max-w-4xl mx-auto mb-2 text-sm">
          <span className="text-gray-600">
            {asksFollowUp
              ? 'Following up on the ruling above. The lawyer keeps its sources and can search for more.'
              : 'Asking a new question. The lawyer starts from a fresh search.'}
          </span>
          <label className="flex items-center gap-2 text-gray-700 cursor-pointer select-none">
            <span>Follow up</span>
            <button
              type="button"
              role="switch"
              aria-checked={asksFollowUp}
              aria-label="Ask as a follow-up to the ruling above"
              onClick={() => onFollowUpChange?.(!followUp)}
              className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
                asksFollowUp ? 'bg-primary-600' : 'bg-gray-200'
              }`}
            >
              <span
                className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
                  asksFollowUp ? 'translate-x-6' : 'translate-x-1'
                }`}
              />
            </button>
          </label>
        </div>
      )}
      <div className="flex gap-3 items-end max-w-4xl mx-auto">
        <div className="flex-1 relative">
          <textarea
            ref={textareaRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={asksFollowUp ? 'Ask a follow-up question...' : 'Ask a rules question...'}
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
