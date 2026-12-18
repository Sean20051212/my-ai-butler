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
  /** Who tidies memory after each turn: the chat model, or the local Ollama model. */
  memory_llm: 'chat' | 'local';
  proactive_enabled: boolean;
  /** Read each reply's spoken summary aloud in the main window (POST /tts). */
  tts_enabled: boolean;
  /** Hands-free voice input may talk over a reply being read (for headphones). */
  voice_barge_in: boolean;
  allowed_folders: string[];
  /** Id of the persona card in use (switch with activatePersona). */
  active_persona: string;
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
  | { type: 'voice'; emotion: string; text: string; fallback?: boolean }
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

export const updateSettings = (patch: Partial<Omit<Settings, 'cloud_providers' | 'web_search_configured' | 'active_persona'>>) =>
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

// ── memory (backend/routes/memory.py) ───────────────────────────────

export type Origin = 'user' | 'assistant' | 'external';
export type Sensitivity = 'none' | 'personal' | 'sensitive' | 'high';
export type FactCategory = 'profile' | 'preference' | 'plan' | 'event' | 'knowledge';

export interface MemoryFact {
  id: string;
  entity_id: string | null;
  category: FactCategory;
  content: string;
  valid_from: string;
  invalid_at: string | null;
  origin: Origin;
  sensitivity: Sensitivity;
  created_at: string;
}

export interface MemoryEntity {
  id: string;
  kind: string;
  name: string;
  aliases: string[];
  summary: string;
  status: 'ongoing' | 'done' | 'cancelled' | null;
  due_at: string | null;
  ended_at: string | null;
  origin: Origin;
  sensitivity: Sensitivity;
  created_at: string;
}

export interface MemoryRelation {
  id: string;
  src_id: string;
  rel: string;
  dst_id: string;
  invalid_at: string | null;
  origin: Origin;
}

export interface MemoryEpisode {
  id: string;
  conversation_id: string | null;
  summary: string;
  sensitivity: Sensitivity;
  origin: 'assistant' | 'external';
  ended_at: string;
  entity_ids: string[];
}

export interface MemoryData {
  entities: MemoryEntity[];
  relations: MemoryRelation[];
  facts: MemoryFact[];
  episodes: MemoryEpisode[];
  status: {
    enabled: boolean;
    memory_llm: 'chat' | 'local';
    vector_search: { model: string; remote: boolean } | null;
  };
}

/** What a turn changed in memory, stored on the reply's meta.memory. */
export interface MemoryChange {
  action: 'added' | 'updated' | 'done' | 'cancelled' | 'reopened' | 'invalidated' | 'forgotten' | 'linked';
  kind: 'entity' | 'fact' | 'relation';
  id: string;
  text: string;
  origin: Origin;
  sensitivity: Sensitivity;
}

export type MemoryNote = { pending: true } | { changes: MemoryChange[]; refused: string[] } | null;

export const getMemory = () => request<MemoryData>('/memory');
export const clearMemory = () => request<void>('/memory/clear', { method: 'POST' });

export const editFact = (id: string, patch: { content?: string; category?: FactCategory; sensitivity?: 'sensitive' | 'none' }) =>
  request<MemoryFact>(`/memory/facts/${id}`, { method: 'PATCH', body: JSON.stringify(patch) });
export const invalidateFact = (id: string) =>
  request<MemoryFact>(`/memory/facts/${id}/invalidate`, { method: 'POST' });
export const deleteFact = (id: string) => request<void>(`/memory/facts/${id}`, { method: 'DELETE' });

export const editEntity = (id: string, patch: { name?: string; summary?: string; due_at?: string; status?: string; aliases?: string[] }) =>
  request<MemoryEntity>(`/memory/entities/${id}`, { method: 'PATCH', body: JSON.stringify(patch) });
export const deleteEntity = (id: string) => request<void>(`/memory/entities/${id}`, { method: 'DELETE' });
export const deleteRelation = (id: string) => request<void>(`/memory/relations/${id}`, { method: 'DELETE' });

export const editEpisode = (id: string, summary: string) =>
  request<MemoryEpisode>(`/memory/episodes/${id}`, { method: 'PATCH', body: JSON.stringify({ summary }) });
export const deleteEpisode = (id: string) => request<void>(`/memory/episodes/${id}`, { method: 'DELETE' });

/** Delete whatever a 「已更新記憶」 item points at. */
export const deleteMemoryItem = (kind: MemoryChange['kind'], id: string) =>
  kind === 'fact' ? deleteFact(id) : kind === 'entity' ? deleteEntity(id) : deleteRelation(id);

/** The whole memory as a JSON file (Blob) for the export button. */
export async function exportMemory(): Promise<Blob> {
  let resp: Response;
  try {
    resp = await authFetch(`${API_BASE}/memory/export`);
  } catch {
    throw new ApiError(OFFLINE);
  }
  if (!resp.ok) throw new ApiError(await describe(resp));
  return resp.blob();
}

// ── persona cards (backend/routes/personas.py) ──────────────────────
export type AppearanceKind = 'none' | 'image' | 'live2d';
export const EMOTIONS = ['neutral', 'happy', 'angry', 'sad', 'surprised', 'shy'] as const;
export type ImageSlot = 'default' | (typeof EMOTIONS)[number];

/** The editable fields of a card. */
export type PersonaFields = Pick<Persona, 'name' | 'personality' | 'speaking_style' | 'examples'> & {
  appearance: { kind: AppearanceKind };
};

export interface Persona {
  id: string;
  name: string;
  personality: string;
  speaking_style: string;
  examples: { user: string; reply: string }[];
  appearance: {
    kind: AppearanceKind;
    images?: Partial<Record<ImageSlot, string>>;
    /** The uploaded Live2D model's settings file (xxx.model3.json), if any. */
    live2d?: string;
  };
  builtin: boolean;
  /** Built-in card only: the user changed it (「還原預設」 brings it back). */
  modified?: boolean;
  created_at: string;
  updated_at: string;
}

export const listPersonas = () => request<{ personas: Persona[]; active_id: string }>('/personas');
export const getPersona = (id: string) => request<Persona>(`/personas/${id}`);
export const activatePersona = (id: string) => request<Persona>(`/personas/${id}/activate`, { method: 'POST' });
export const createPersona = (fields: PersonaFields) =>
  request<Persona>('/personas', { method: 'POST', body: JSON.stringify(fields) });
export const updatePersona = (id: string, fields: Partial<PersonaFields>) =>
  request<Persona>(`/personas/${id}`, { method: 'PATCH', body: JSON.stringify(fields) });
export const deletePersona = (id: string) => request<void>(`/personas/${id}`, { method: 'DELETE' });
export const duplicatePersona = (id: string) => request<Persona>(`/personas/${id}/duplicate`, { method: 'POST' });
export const resetDefaultPersona = () => request<Persona>('/personas/default/reset', { method: 'POST' });
export const uploadPersonaImage = (id: string, slot: ImageSlot, file: File) =>
  request<Persona>(`/personas/${id}/images/${slot}`, {
    method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' },
  });
export const deletePersonaImage = (id: string, slot: ImageSlot) =>
  request<Persona>(`/personas/${id}/images/${slot}`, { method: 'DELETE' });

/** A persona picture as an object URL (the backend needs the token, so <img src> can't load it directly).
 *  The caller revokes it with URL.revokeObjectURL when done. */
export async function personaImageUrl(id: string, slot: ImageSlot): Promise<string> {
  const resp = await authFetch(`${API_BASE}/personas/${id}/images/${slot}`);
  if (!resp.ok) throw new ApiError(`讀取圖片失敗（${resp.status}）`);
  return URL.createObjectURL(await resp.blob());
}

export const uploadPersonaLive2d = (id: string, file: File) =>
  request<Persona>(`/personas/${id}/live2d`, {
    method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream' },
  });
export const deletePersonaLive2d = (id: string) =>
  request<Persona>(`/personas/${id}/live2d`, { method: 'DELETE' });

/** A Live2D model ready for the engine: its settings JSON with every file it
 *  points at swapped for an object URL (the backend needs the token, so the
 *  engine can't load the files by itself). Revoke `urls` when done. */
export interface LoadedModel {
  settings: Record<string, any>;
  urls: string[];
  /** The texture object URLs (PixiJS needs to be told they are images). */
  textures: string[];
  expressions: string[];
}

export async function fetchLive2dModel(id: string, settingsName: string): Promise<LoadedModel> {
  const base = `${API_BASE}/personas/${id}/live2d/`;
  const get = async (rel: string) => {
    let resp: Response;
    try {
      resp = await authFetch(base + rel.split('/').map(encodeURIComponent).join('/'));
    } catch {
      throw new ApiError(OFFLINE);
    }
    if (!resp.ok) throw new ApiError(`讀取模型檔案失敗（${resp.status}）：${rel}`);
    return resp;
  };
  const settings = await (await get(settingsName)).json();
  const refs = settings?.FileReferences;
  if (!refs || typeof refs.Moc !== 'string' || !Array.isArray(refs.Textures)) {
    throw new ApiError('模型設定檔格式不對');
  }
  const urls: string[] = [];
  const blob = async (rel: string) => {
    const url = URL.createObjectURL(await (await get(rel)).blob());
    urls.push(url);
    return url;
  };
  const optional = async (rel: unknown) => (typeof rel === 'string' ? blob(rel) : undefined);
  try {
    const motions = refs.Motions && typeof refs.Motions === 'object' ? refs.Motions : {};
    const [moc, textures, physics, pose, displayInfo, userData] = await Promise.all([
      blob(refs.Moc),
      Promise.all(refs.Textures.map((t: string) => blob(t))),
      optional(refs.Physics), optional(refs.Pose), optional(refs.DisplayInfo), optional(refs.UserData),
      Promise.all((refs.Expressions ?? []).map(async (e: any) => { e.File = await blob(e.File); })),
      Promise.all(Object.values(motions).flatMap((group: any) => (Array.isArray(group) ? group : []).map(
        async (m: any) => { m.File = await blob(m.File); delete m.Sound; }))),
    ]);
    Object.assign(refs, { Moc: moc, Textures: textures });
    for (const [key, url] of Object.entries({ Physics: physics, Pose: pose, DisplayInfo: displayInfo, UserData: userData })) {
      if (url) refs[key] = url;
    }
  } catch (err) {
    urls.forEach((u) => URL.revokeObjectURL(u));
    throw err;
  }
  // Every file is an absolute object URL now; this only names the model.
  settings.url = `persona/${settingsName}`;
  const expressions = (refs.Expressions ?? []).map((e: any) => String(e.Name ?? ''));
  return { settings, urls, textures: refs.Textures, expressions };
}

// ── speech (backend/routes/tts.py) ──────────────────────────────────

/** WAV audio for one sentence, or null when there is nothing to say. */
export async function synthesizeSpeech(text: string, signal?: AbortSignal): Promise<Blob | null> {
  let resp: Response;
  try {
    resp = await authFetch(`${API_BASE}/tts`, {
      method: 'POST', signal,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err;
    throw new ApiError(OFFLINE);
  }
  if (resp.status === 204) return null;
  if (!resp.ok) throw new ApiError(await describe(resp));
  return resp.blob();
}

/** Text of one recorded utterance (WAV); "" when nothing was said. */
export async function transcribeSpeech(wav: Blob): Promise<string> {
  const body = await request<{ text: string }>('/stt', {
    method: 'POST', body: wav, headers: { 'Content-Type': 'application/octet-stream' },
  });
  return body.text;
}
