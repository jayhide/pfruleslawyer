import { useReducer, useCallback, useRef } from 'react';
import type {
  ChatState,
  Settings,
  Message,
  ToolCallData,
  SourceInfo,
  Transcript,
  Conversation,
  LookupResultInfo,
  CiteResponse,
  BuildResponse,
  QueryMode,
} from '../types';
import { initialChatState } from '../types';
import { streamQuestion, lookupQuestion, citeQuestion, buildQuestion } from '../services/api';

type ChatAction =
  | { type: 'START_STREAMING'; question: string; isFollowUp: boolean; mode: QueryMode }
  | { type: 'COMPLETE_LOOKUP'; results: LookupResultInfo[]; searchMs: number }
  | { type: 'COMPLETE_CITE'; response: CiteResponse }
  | { type: 'COMPLETE_BUILD'; response: BuildResponse }
  | { type: 'APPEND_TEXT'; text: string }
  | { type: 'ADD_TOOL_CALL'; toolCall: ToolCallData }
  | { type: 'ADD_SOURCES'; sources: SourceInfo[] }
  | { type: 'SET_CITATIONS'; citations: SourceInfo[] }
  | { type: 'TURN_COMPLETE'; isFinal: boolean }
  | { type: 'SET_ERROR'; error: string }
  | { type: 'SET_TRANSCRIPT'; transcript: Transcript }
  | { type: 'SET_CONVERSATION'; conversation: Conversation }
  | { type: 'COMPLETE_STREAMING' }
  | { type: 'CLEAR' }
  | { type: 'ABORT' };

function generateId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case 'START_STREAMING': {
      const userMessage: Message = {
        id: generateId(),
        role: 'user',
        content: action.question,
        timestamp: new Date(),
        isFollowUp: action.isFollowUp,
      };
      return {
        ...state,
        messages: [...state.messages, userMessage],
        // A new question drops the old conversation; a follow-up keeps it
        // until the server returns the extended one.
        conversation: action.isFollowUp ? state.conversation : null,
        isStreaming: true,
        currentMode: action.mode,
        currentTurnText: '',
        accumulatedReasoning: '',
        currentToolCalls: [],
        currentSources: [],
        currentCitations: [],
        currentTranscript: null,
        error: null,
      };
    }

    case 'COMPLETE_LOOKUP': {
      const lookupMessage: Message = {
        id: generateId(),
        role: 'assistant',
        content: '',
        timestamp: new Date(),
        lookup: action.results,
        lookupMs: action.searchMs,
      };
      return {
        ...state,
        messages: [...state.messages, lookupMessage],
        isStreaming: false,
      };
    }

    case 'COMPLETE_CITE': {
      const citeMessage: Message = {
        id: generateId(),
        role: 'assistant',
        content: '',
        timestamp: new Date(),
        cite: action.response,
        sources: action.response.sources,
      };
      return {
        ...state,
        messages: [...state.messages, citeMessage],
        // The lawyer's research can be followed up on like a ruling
        conversation: action.response.conversation ?? state.conversation,
        isStreaming: false,
      };
    }

    case 'COMPLETE_BUILD': {
      const buildMessage: Message = {
        id: generateId(),
        role: 'assistant',
        content: '',
        timestamp: new Date(),
        build: action.response,
        sources: action.response.sources,
      };
      return {
        ...state,
        messages: [...state.messages, buildMessage],
        // "Make it a halfling" revises the builds in the same conversation
        conversation: action.response.conversation ?? state.conversation,
        isStreaming: false,
      };
    }

    case 'APPEND_TEXT':
      return {
        ...state,
        currentTurnText: state.currentTurnText + action.text,
      };

    case 'ADD_TOOL_CALL':
      return {
        ...state,
        currentToolCalls: [...state.currentToolCalls, action.toolCall],
      };

    case 'ADD_SOURCES': {
      // Deduplicate by source number (a re-delivered section keeps its number)
      const key = (s: SourceInfo) => (s.n != null ? `n:${s.n}` : s.url);
      const existing = new Set(state.currentSources.map(key));
      const newSources = action.sources.filter(s => !existing.has(key(s)));
      return {
        ...state,
        currentSources: [...state.currentSources, ...newSources],
      };
    }

    case 'SET_CITATIONS':
      return {
        ...state,
        currentCitations: action.citations,
      };

    case 'TURN_COMPLETE': {
      if (action.isFinal) {
        // Final turn - current text is the answer, don't move to reasoning
        return state;
      }
      // Not final - this turn's text was reasoning, accumulate it
      const newReasoning = state.currentTurnText
        ? state.accumulatedReasoning
          ? state.accumulatedReasoning + '\n\n---\n\n' + state.currentTurnText
          : state.currentTurnText
        : state.accumulatedReasoning;
      return {
        ...state,
        accumulatedReasoning: newReasoning,
        currentTurnText: '',
      };
    }

    case 'SET_ERROR':
      return {
        ...state,
        isStreaming: false,
        error: action.error,
      };

    case 'SET_TRANSCRIPT':
      return {
        ...state,
        currentTranscript: action.transcript,
      };

    case 'SET_CONVERSATION':
      return {
        ...state,
        conversation: action.conversation,
      };

    case 'COMPLETE_STREAMING': {
      const assistantMessage: Message = {
        id: generateId(),
        role: 'assistant',
        content: state.currentTurnText,
        timestamp: new Date(),
        toolCalls:
          state.currentToolCalls.length > 0
            ? state.currentToolCalls
            : undefined,
        reasoning: state.accumulatedReasoning || undefined,
        sources:
          state.currentSources.length > 0
            ? state.currentSources
            : undefined,
        citations:
          state.currentCitations.length > 0
            ? state.currentCitations
            : undefined,
        transcript: state.currentTranscript || undefined,
      };
      return {
        ...state,
        messages: [...state.messages, assistantMessage],
        isStreaming: false,
        currentTurnText: '',
        accumulatedReasoning: '',
        currentToolCalls: [],
        currentSources: [],
        currentCitations: [],
        currentTranscript: null,
      };
    }

    case 'CLEAR':
      return initialChatState;

    case 'ABORT': {
      // Combine any accumulated reasoning with current turn text for the partial message
      const partialContent = state.currentTurnText || state.accumulatedReasoning;
      return {
        ...state,
        isStreaming: false,
        // Keep any accumulated text as a partial message
        ...(partialContent && {
          messages: [
            ...state.messages,
            {
              id: generateId(),
              role: 'assistant' as const,
              content: (state.currentTurnText || state.accumulatedReasoning) + '\n\n*[Response interrupted]*',
              timestamp: new Date(),
              toolCalls:
                state.currentToolCalls.length > 0
                  ? state.currentToolCalls
                  : undefined,
              sources:
                state.currentSources.length > 0
                  ? state.currentSources
                  : undefined,
            },
          ],
        }),
        currentTurnText: '',
        accumulatedReasoning: '',
        currentToolCalls: [],
        currentSources: [],
        currentCitations: [],
        currentTranscript: null,
      };
    }

    default:
      return state;
  }
}

/**
 * Custom hook for managing streaming questions and chat state.
 */
export function useStreamingQuestion() {
  const [state, dispatch] = useReducer(chatReducer, initialChatState);
  const abortControllerRef = useRef<AbortController | null>(null);

  // The conversation lives in reducer state; the ref lets askQuestion read
  // the latest one without being recreated on every answer.
  const conversationRef = useRef<Conversation | null>(null);
  conversationRef.current = state.conversation;

  const askQuestion = useCallback(
    async (question: string, settings: Settings, followUp = false) => {
      // Abort any existing request
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }

      // A lookup never continues a conversation: there is no judge to follow up with.
      const conversation = followUp && settings.mode !== 'lookup' ? conversationRef.current : null;
      const isFollowUp = conversation !== null;

      abortControllerRef.current = new AbortController();
      dispatch({ type: 'START_STREAMING', question, isFollowUp, mode: settings.mode });

      if (settings.mode === 'lookup' || settings.mode === 'cite' || settings.mode === 'build') {
        try {
          if (settings.mode === 'build') {
            const response = await buildQuestion(question, settings, conversation, abortControllerRef.current.signal);
            dispatch({ type: 'COMPLETE_BUILD', response });
          } else if (settings.mode === 'cite') {
            const response = await citeQuestion(question, settings, conversation, abortControllerRef.current.signal);
            dispatch({ type: 'COMPLETE_CITE', response });
          } else {
            const response = await lookupQuestion(question, settings, abortControllerRef.current.signal);
            dispatch({ type: 'COMPLETE_LOOKUP', results: response.results, searchMs: response.search_ms });
          }
        } catch (error) {
          if (error instanceof Error && error.name === 'AbortError') {
            dispatch({ type: 'ABORT' });
          } else {
            dispatch({
              type: 'SET_ERROR',
              error: error instanceof Error ? error.message : String(error),
            });
          }
        } finally {
          abortControllerRef.current = null;
        }
        return;
      }

      try {
        for await (const event of streamQuestion(question, settings, conversation)) {
          // Check if aborted
          if (abortControllerRef.current?.signal.aborted) {
            dispatch({ type: 'ABORT' });
            return;
          }

          switch (event.event) {
            case 'text':
              dispatch({ type: 'APPEND_TEXT', text: event.data.content });
              break;
            case 'tool_call':
              dispatch({ type: 'ADD_TOOL_CALL', toolCall: event.data });
              break;
            case 'tool_result':
              // Extract sources from tool results
              if (event.data.sources) {
                dispatch({ type: 'ADD_SOURCES', sources: event.data.sources });
              } else if (event.data.source) {
                dispatch({ type: 'ADD_SOURCES', sources: [event.data.source] });
              }
              break;
            case 'sources':
              dispatch({ type: 'ADD_SOURCES', sources: event.data.sources });
              break;
            case 'citations':
              dispatch({ type: 'SET_CITATIONS', citations: event.data.citations });
              break;
            case 'turn_complete':
              dispatch({ type: 'TURN_COMPLETE', isFinal: event.data.is_final });
              break;
            case 'error':
              dispatch({ type: 'SET_ERROR', error: event.data.message });
              return;
            case 'done':
              if (event.data.transcript) {
                dispatch({ type: 'SET_TRANSCRIPT', transcript: event.data.transcript });
              }
              if (event.data.conversation) {
                dispatch({ type: 'SET_CONVERSATION', conversation: event.data.conversation });
              }
              dispatch({ type: 'COMPLETE_STREAMING' });
              return;
          }
        }
        // If stream ends without 'done' event
        dispatch({ type: 'COMPLETE_STREAMING' });
      } catch (error) {
        if (error instanceof Error && error.name === 'AbortError') {
          dispatch({ type: 'ABORT' });
        } else {
          dispatch({
            type: 'SET_ERROR',
            error: error instanceof Error ? error.message : String(error),
          });
        }
      } finally {
        abortControllerRef.current = null;
      }
    },
    []
  );

  const abort = useCallback(() => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      dispatch({ type: 'ABORT' });
    }
  }, []);

  const clearChat = useCallback(() => {
    dispatch({ type: 'CLEAR' });
  }, []);

  return {
    state,
    askQuestion,
    abort,
    clearChat,
  };
}
