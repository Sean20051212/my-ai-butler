// Thin client for the FastAPI backend. Every call throws ApiError with a
// message that can be shown to the user as-is.

export const API_BASE = (import.meta.env.VITE_API_BASE ?? 'http://127.0.0.1:8000').replace(/\/$/, '');

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: number;
  conversation_id: string;
  role: 'user' | 'assistant' | 'system' | 'tool';
  content: string;
  /** Structured extras: an assistant's tool_calls, a tool result's tool_call_id, … */
  meta?: Record<string, unknown> | null;
  created_at: string;
}

export interface CloudProvider {
  name: string;
  base_url: string;
  model: string;
  has_key: boolean;
}

export interface Settings {
  llm_provider: 'ollama' | 'cloud';
  chat_model: string;
  active_cloud: string;
  cloud_providers: CloudProvider[];
  memory_enabled: boolean;
  proactive_enabled: boolean;
  roleplay_enabled: boolean;
  allowed_folders: string[];
  web_search_configured: boolean;
}

export interface ToolCallInfo {
  id: string;
  name: string;
  server: string | null;
  tool: string;
  arguments: unknown;
  needs_confirmation: boolean;
  confirm_reason: 'changes' | 'outbound' | null;
}

export interface ToolsStatus {
  servers: Record<string, string>;
  tools: { name: string; server: string; tool: string; description: string; read_only: boolean }[];
}

/** Events streamed by POST /conversations/{id}/messages (see backend/chat_turn.py). */
export type ChatEvent =
  | { type: 'user_message'; message: Message }
  | { type: 'emotion'; emotion: string }
  | { type: 'token'; text: string }
  | { type: 'thinking'; text: string }
  | { type: 'tool_call'; call: ToolCallInfo }
  | { type: 'confirm_request'; id: string; name: string; server: string; tool: string;
      description: string; reason: 'changes' | 'outbound'; arguments: unknown }
  | { type: 'tool_result'; id: string; ok: boolean; summary: string; truncated: boolean }
  | { type: 'done'; message: Message }
  | { type: 'error'; error: string };

export class ApiError extends Error {}

// ── access token (backend/auth.py) ──────────────────────────────────
let token = '';

async function loadToken(force = false): Promise<string> {
  if (token && !force) return token;
  if (window.butler) token = (await window.butler.getToken().catch(() => '')) || '';
  else token = import.meta.env.VITE_API_TOKEN ?? '';
  return token;
}

/** fetch with the token; on 401, re-read it once (the backend may have just started). */
async function authFetch(url: string, init: RequestInit = {}): Promise<Response> {
  for (let attempt = 0; attempt < 2; attempt++) {
    const headers = { ...(init.headers as Record<string, string> | undefined), 'X-Butler-Token': await loadToken(attempt > 0) };
    const resp = await fetch(url, { ...init, headers });
    if (resp.status !== 401 || attempt > 0) return resp;
  }
  throw new Error('unreachable');
}

const UNAUTHORIZED = '後端拒絕連線（通行碼不符）。請重新啟動程式；若仍失敗，刪除 data/auth_token 後重新啟動後端。';

const OFFLINE = '連不上後端服務，請確認後端已啟動（start.bat 或 python -m uvicorn server:app）。';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await authFetch(API_BASE + path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    });
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err;
    throw new ApiError(OFFLINE);
  }
  if (!resp.ok) throw new ApiError(await describe(resp));
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

async function describe(resp: Response): Promise<string> {
  if (resp.status === 401) return UNAUTHORIZED;
  try {
    const body = await resp.json();
    if (typeof body?.detail === 'string') return `${resp.status}：${body.detail}`;
  } catch {
    /* not JSON */
  }
  return `後端回應錯誤（${resp.status}）`;
}

// ── conversations ───────────────────────────────────────────────────

export const listConversations = () => request<Conversation[]>('/conversations');

export const createConversation = (title?: string) =>
  request<Conversation>('/conversations', { method: 'POST', body: JSON.stringify({ title }) });

export const renameConversation = (id: string, title: string) =>
  request<Conversation>(`/conversations/${id}`, { method: 'PATCH', body: JSON.stringify({ title }) });

export const deleteConversation = (id: string) =>
  request<void>(`/conversations/${id}`, { method: 'DELETE' });

export const getMessages = (id: string) => request<Message[]>(`/conversations/${id}/messages`);

/**
 * Send a message and receive the reply as a stream of events.
 * Aborting *signal* stops generation; the backend keeps the partial reply.
 */
export async function sendMessage(
  id: string,
  content: string,
  onEvent: (event: ChatEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  let resp: Response;
  try {
    resp = await authFetch(`${API_BASE}/conversations/${id}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
      signal,
    });
  } catch (err) {
    if ((err as Error).name === 'AbortError') return;
    throw new ApiError(OFFLINE);
  }
  if (!resp.ok || !resp.body) throw new ApiError(await describe(resp));

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep: number;
      while ((sep = buffer.indexOf('\n\n')) >= 0) {
        const block = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        for (const line of block.split('\n')) {
          if (!line.startsWith('data: ')) continue;
          try {
            onEvent(JSON.parse(line.slice(6)) as ChatEvent);
          } catch {
            /* ignore a malformed event rather than abort the reply */
          }
        }
      }
    }
  } catch (err) {
    if ((err as Error).name === 'AbortError') return;
    throw new ApiError('回覆中途中斷，請再試一次。');
  }
}

// ── settings ────────────────────────────────────────────────────────

export const getSettings = () => request<Settings>('/settings');

export const updateSettings = (patch: Partial<Omit<Settings, 'cloud_providers' | 'web_search_configured'>>) =>
  request<Settings>('/settings', { method: 'POST', body: JSON.stringify(patch) });

export const addCloudProvider = (p: { name: string; base_url: string; model: string; api_key: string }) =>
  request<Settings>('/cloud-providers', { method: 'POST', body: JSON.stringify(p) });

export const deleteCloudProvider = (name: string) =>
  request<Settings>(`/cloud-providers/${encodeURIComponent(name)}`, { method: 'DELETE' });


// ── agent tools ─────────────────────────────────────────────────────

export const getTools = () => request<ToolsStatus>('/tools');

export interface GoogleStatus {
  configured: boolean;
  services: { name: string; label: string; connected: boolean; status: string | null }[];
  login: { pending: boolean; result: string | null } | null;
}

export const getGoogle = () => request<GoogleStatus>('/google');
export const connectGoogle = (services: string[]) =>
  request<{ auth_url: string }>('/google/connect', { method: 'POST', body: JSON.stringify({ services }) });
export const disconnectGoogle = () => request<GoogleStatus>('/google/disconnect', { method: 'POST' });

/** Answer a pending "may I run this tool?" question. */
export const answerConfirmation = (conversationId: string, id: string, approve: boolean) =>
  request<{ ok: boolean }>(`/conversations/${conversationId}/confirm`, {
    method: 'POST', body: JSON.stringify({ id, approve }),
  });
