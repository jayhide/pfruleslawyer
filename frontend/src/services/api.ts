import type {
  Settings,
  SSEEvent,
  HealthResponse,
  StatsResponse,
  Conversation,
  LookupResponse,
  CiteResponse,
  BuildResponse,
  MeResponse,
} from '../types';

/** An API response the server refused; `status` is the HTTP code, `message` is fit to show. */
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

/**
 * Behind Cloudflare Access an expired session does not come back as a 401:
 * the fetch is redirected to the login page and returns HTML. Reloading the
 * page lets Cloudflare prompt for a new sign-in.
 */
function sessionExpired(response: Response): boolean {
  if (response.redirected && !new URL(response.url, window.location.href).pathname.startsWith('/api/')) {
    return true;
  }
  const type = response.headers.get('content-type') || '';
  return response.ok && type.includes('text/html');
}

const FRIENDLY: Record<number, string> = {
  401: 'Your session has expired; reload the page to sign in again.',
  413: 'This conversation has grown too large to continue; start a new question.',
  429: 'Slow down a little: this server limits how many questions it answers.',
  503: 'The server cannot check your sign-in right now; try again in a minute.',
};

/**
 * fetch() for the API: throws an `ApiError` with a message fit to show for any
 * non-OK response (the server's `detail` when it sent one), and reloads the
 * page when the Cloudflare Access session has expired.
 */
export async function apiFetch(input: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(input, init);
  if (sessionExpired(response)) {
    window.location.reload();
    throw new ApiError(401, FRIENDLY[401]);
  }
  if (!response.ok) {
    let message = FRIENDLY[response.status] || `HTTP ${response.status}: ${response.statusText}`;
    try {
      const body = await response.json();
      if (typeof body?.detail === 'string') message = body.detail;
    } catch {
      // not JSON; keep the friendly message
    }
    throw new ApiError(response.status, message);
  }
  return response;
}

/**
 * Stream a rules question to the API and yield SSE events.
 *
 * With a conversation (from a previous `done` event), the question is asked
 * as a follow-up to it.
 */
export async function* streamQuestion(
  question: string,
  settings: Settings,
  conversation: Conversation | null = null
): AsyncGenerator<SSEEvent> {
  const response = await apiFetch('/api/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      question,
      n_results: settings.n_results,
      model: settings.model,
      rerank: settings.rerank,
      use_tools: settings.use_tools,
      reranker_model: settings.reranker_model,
      verbose: settings.verbose,
      conversation,
    }),
  });

  if (!response.body) {
    throw new Error('Response body is null');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let currentEventType: string | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split('\n');
    buffer = lines.pop() || '';

    for (const line of lines) {
      if (line.startsWith('event: ')) {
        currentEventType = line.slice(7).trim();
      } else if (line.startsWith('data: ') && currentEventType) {
        try {
          const data = JSON.parse(line.slice(6));
          yield { event: currentEventType, data } as SSEEvent;
        } catch {
          console.warn('Failed to parse SSE data:', line);
        }
        currentEventType = null;
      }
    }
  }

  // Process any remaining buffer
  if (buffer.trim()) {
    const lines = buffer.split('\n');
    for (const line of lines) {
      if (line.startsWith('event: ')) {
        currentEventType = line.slice(7).trim();
      } else if (line.startsWith('data: ') && currentEventType) {
        try {
          const data = JSON.parse(line.slice(6));
          yield { event: currentEventType, data } as SSEEvent;
        } catch {
          console.warn('Failed to parse SSE data:', line);
        }
      }
    }
  }
}

/**
 * Look up the rules behind a question: ranked sections with snippets, no
 * ruling. Plain JSON; there is nothing to stream.
 */
export async function lookupQuestion(
  question: string,
  settings: Settings,
  signal?: AbortSignal
): Promise<LookupResponse> {
  const response = await apiFetch('/api/lookup', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      question,
      n_results: settings.n_results,
      rerank: settings.rerank,
      reranker_model: settings.reranker_model,
      extractive: settings.lookup_extractive,
      verbose: settings.verbose,
    }),
    signal,
  });
  return response.json();
}

/**
 * Have the lawyer research a question (initial search plus its own
 * follow-up searches) and return verified verbatim quotations instead of
 * a ruling. Plain JSON; the lawyer's reasoning is not shown. With a
 * conversation, the question is a follow-up to it.
 */
export async function citeQuestion(
  question: string,
  settings: Settings,
  conversation: Conversation | null = null,
  signal?: AbortSignal
): Promise<CiteResponse> {
  const response = await apiFetch('/api/cite', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      question,
      n_results: settings.n_results,
      model: settings.model,
      rerank: settings.rerank,
      use_tools: settings.use_tools,
      reranker_model: settings.reranker_model,
      verbose: settings.verbose,
      conversation,
    }),
    signal,
  });
  return response.json();
}

/**
 * Builder mode: survey the character options for a goal and propose builds.
 * Plain JSON after the builder has browsed and read (one to two minutes). With a
 * conversation, the message revises the previous answer.
 */
export async function buildQuestion(
  question: string,
  settings: Settings,
  conversation: Conversation | null = null,
  signal?: AbortSignal
): Promise<BuildResponse> {
  const response = await apiFetch('/api/build', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      question,
      model: settings.model,
      verbose: settings.verbose,
      conversation,
    }),
    signal,
  });
  return response.json();
}

/**
 * Check API health.
 */
export async function checkHealth(): Promise<HealthResponse> {
  const response = await apiFetch('/api/health');
  return response.json();
}

/**
 * Get vector store statistics.
 */
export async function getStats(): Promise<StatsResponse> {
  const response = await apiFetch('/api/stats');
  return response.json();
}

/**
 * Who is signed in (null when the server runs without Cloudflare Access) and
 * which models it offers.
 */
export async function getMe(): Promise<MeResponse> {
  const response = await apiFetch('/api/me');
  return response.json();
}
