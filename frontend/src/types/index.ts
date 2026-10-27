export type RerankerModel = 'ms-marco' | 'bge-large' | 'llm-haiku' | 'jev';

// 'ruling' asks the lawyer for an answer; 'lookup' returns the matching
// rules sections with snippets and no LLM; 'cite' has the lawyer research
// the question (follow-up searches included) but return verbatim quotes
// instead of a ruling; 'build' surveys the character options for a goal
// and proposes builds.
export type QueryMode = 'ruling' | 'lookup' | 'cite' | 'build';

export type ModelName = 'sonnet' | 'opus' | 'haiku';

// Settings types - mirrors backend AskRequest model
export interface Settings {
  mode: QueryMode; // default 'ruling'
  lookup_extractive: boolean; // default false - lookup mode quotes chosen by Claude Haiku
  model: ModelName;
  n_results: number; // 1-20, default 7
  rerank: boolean; // default true
  use_tools: boolean; // default true
  reranker_model: RerankerModel | null; // default null
  verbose: boolean; // default false - enables server-side debug logging
  show_reasoning: boolean; // default false - show AI reasoning in UI
  show_transcript: boolean; // default false - show transcript debug button
}

export const DEFAULT_SETTINGS: Settings = {
  mode: 'ruling',
  lookup_extractive: false,
  model: 'sonnet',
  n_results: 7,
  rerank: true,
  use_tools: true,
  reranker_model: null,
  verbose: false,
  show_reasoning: false,
  show_transcript: false,
};

// API request/response types
export interface AskRequest {
  question: string;
  n_results?: number;
  model?: ModelName;
  rerank?: boolean;
  use_tools?: boolean;
  reranker_model?: RerankerModel | null;
  conversation?: Conversation | null; // makes the question a follow-up
}

export interface AskResponse {
  answer: string;
  question: string;
  conversation?: Conversation;
}

// The conversation with the judge, as the server last returned it. The
// server keeps no state: sending this back with a question makes it a
// follow-up that keeps the judge's history and source numbering.
export interface Conversation {
  messages: TranscriptMessage[];
  sources: SourceInfo[];
}

// Lookup mode: the part of a section shown for a result. `highlights` are
// [start, end] character spans of query terms in `text`.
export interface SnippetInfo {
  text: string;
  heading: string | null;
  whole_section: boolean;
  truncated_start: boolean;
  truncated_end: boolean;
  highlights: [number, number][];
  highlight_kind: 'terms' | 'answer'; // query terms, or the key phrases Haiku marked as answering
  extracted: boolean; // text is verbatim quotes chosen by Claude Haiku
}

export interface LookupResultInfo extends SourceInfo {
  category: string | null;
  description: string;
  score: number;
  primary: boolean; // close enough to the top score to show expanded
  snippet: SnippetInfo;
  jev_answers?: number | null;
  jev_defines?: number | null;
}

export interface LookupResponse {
  question: string;
  results: LookupResultInfo[];
  search_ms: number;
}

// Cite mode: one verbatim quotation, checked against the section text on
// the server. `about` is the lawyer's label for what it covers (never a
// conclusion); `url` deep-links to the sub-heading the quote sits under.
export interface QuoteInfo {
  text: string;
  key: [number, number] | null; // span in text of the phrase the question turns on
  about: string | null;
  heading: string | null;
  url: string;
}

export interface CitedSourceInfo extends SourceInfo {
  quotes: QuoteInfo[];
}

export interface CiteResponse {
  question: string;
  citations: CitedSourceInfo[]; // most relevant first
  missing: string[]; // what the lawyer reported it could not find
  dropped: number; // quotes rejected as not verbatim
  unparsed: boolean; // the final message held no citations
  raw: string; // the lawyer's final message, for debugging
  sources: SourceInfo[]; // everything the lawyer read
  conversation?: Conversation | null;
  elapsed_ms: number;
}

// Builder mode: one proposed build, as the builder's JSON block gives it.
export interface BuildFeat {
  name: string;
  via?: string | null; // where a non-general feat comes from (bonus feat, talent...)
  ignores_prereqs?: boolean;
}

export interface BuildLevel {
  level: number;
  feats?: (BuildFeat | string)[];
  class_features?: string[];
  choices?: string[];
}

export interface BuildInfo {
  name?: string;
  summary?: string;
  race?: string | null;
  alternate_racial_traits?: string[];
  class?: string | null;
  archetype?: string | null;
  traits?: string[];
  levels?: BuildLevel[];
  items?: ({ name: string; when?: string } | string)[];
  tradeoff?: string;
}

export interface BuildResponse {
  question: string;
  survey: string; // markdown with [Sn] markers
  builds: BuildInfo[];
  legality: { name: string; problems: string[] }[]; // same order as builds
  builds_unparsed: boolean;
  citations: SourceInfo[];
  sources: SourceInfo[];
  conversation?: Conversation | null;
  tool_calls: number;
  elapsed_ms: number;
}

/** GET /api/me: who is signed in and which models this server offers. */
export interface MeResponse {
  email: string | null;
  auth_enabled: boolean;
  allowed_models: ModelName[];
}

export interface HealthResponse {
  status: string;
  version: string;
}

export interface StatsResponse {
  total_sections: number;
  index_loaded: boolean;
}

// A rules section the judge received. `n` is its SOURCE number, which the
// answer cites as [Sn]. `url` deep-links to the section heading on
// d20pfsrd.com when the page has an anchor for it; `page` is the bare page.
export interface SourceInfo {
  url: string;
  name: string;
  title: string;
  n?: number;
  page?: string;
  heading?: string | null; // matched sub-heading within the section, if any
}

// SSE event types
export interface TextEventData {
  content: string;
}

export interface ToolCallData {
  tool: 'search_rules' | 'follow_link';
  query?: string; // for search_rules
  url?: string; // for follow_link
}

export interface ToolResultData {
  tool: 'search_rules' | 'follow_link';
  sections_found?: number; // for search_rules
  found?: boolean; // for follow_link
  sources?: SourceInfo[]; // for search_rules
  source?: SourceInfo; // for follow_link
}

export interface SourcesEventData {
  sources: SourceInfo[];
}

// Sources the final answer cites with [Sn] markers, in citation order
export interface CitationsEventData {
  citations: SourceInfo[];
}

export interface ErrorData {
  message: string;
}

// Transcript types (matches Claude API message format)
export interface TranscriptContentBlock {
  type: 'text' | 'tool_use' | 'tool_result';
  text?: string;           // for text blocks
  id?: string;             // for tool_use
  name?: string;           // for tool_use
  input?: Record<string, unknown>;  // for tool_use
  tool_use_id?: string;    // for tool_result
  content?: string | TranscriptContentBlock[];  // for tool_result
}

export interface TranscriptMessage {
  role: 'user' | 'assistant';
  content: string | TranscriptContentBlock[];
}

export interface Transcript {
  system_prompt: string;
  messages: TranscriptMessage[];
}

export interface DoneData {
  complete: boolean;
  transcript?: Transcript;
  conversation?: Conversation; // pass back with the next question for a follow-up
}

export interface TurnCompleteData {
  is_final: boolean;
}

export type SSEEventType = 'text' | 'tool_call' | 'tool_result' | 'sources' | 'citations' | 'turn_complete' | 'error' | 'done';

export type SSEEvent =
  | { event: 'text'; data: TextEventData }
  | { event: 'tool_call'; data: ToolCallData }
  | { event: 'tool_result'; data: ToolResultData }
  | { event: 'sources'; data: SourcesEventData }
  | { event: 'citations'; data: CitationsEventData }
  | { event: 'turn_complete'; data: TurnCompleteData }
  | { event: 'error'; data: ErrorData }
  | { event: 'done'; data: DoneData };

// Chat/message types
export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date;
  isFollowUp?: boolean; // user message asked in the running conversation
  toolCalls?: ToolCallData[];
  reasoning?: string; // AI's reasoning text before tool calls
  sources?: SourceInfo[]; // Every section the judge received
  citations?: SourceInfo[]; // The subset the ruling cites, in citation order
  isStreaming?: boolean;
  transcript?: Transcript; // Full API transcript for debugging
  lookup?: LookupResultInfo[]; // Lookup-mode results (content is empty)
  lookupMs?: number;
  cite?: CiteResponse; // Cite-mode results (content is empty)
  build?: BuildResponse; // Builder-mode results (content is empty)
}

export interface ChatState {
  messages: Message[];
  isStreaming: boolean;
  currentMode: QueryMode; // what the in-flight request is
  currentTurnText: string; // Text from current agentic turn
  accumulatedReasoning: string; // Reasoning from previous turns
  currentToolCalls: ToolCallData[];
  currentSources: SourceInfo[]; // Sources accumulated during streaming
  currentCitations: SourceInfo[]; // Cited sources from the citations event
  currentTranscript: Transcript | null; // Transcript from done event
  conversation: Conversation | null; // From the last done event; sent back with a follow-up
  error: string | null;
}

export const initialChatState: ChatState = {
  messages: [],
  isStreaming: false,
  currentMode: 'ruling',
  currentTurnText: '',
  accumulatedReasoning: '',
  currentToolCalls: [],
  currentSources: [],
  currentCitations: [],
  currentTranscript: null,
  conversation: null,
  error: null,
};
