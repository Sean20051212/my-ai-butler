import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ApiError,
  answerConfirmation,
  createConversation,
  getMessages,
  transcribeSpeech,
  sendMessage,
  type ChatEvent,
  type Conversation,
  type Message,
  type MemoryNote,
} from '../api';
import AssistantBlock, { type Part } from './AssistantBlock';
import Composer from './Composer';
import { isSpeaking, stopSpeech } from '../speech';
import { Mic, micSupported, type MicState } from '../voiceInput';

interface Props {
  conversationId: string | null;
  /** A conversation was created by sending the first message of a new chat. */
  onCreated: (conv: Conversation) => void;
  /** Something changed that affects the list (title, ordering). */
  onActivity: () => void;
  onOpenMemory?: () => void;
  /** A reply's hidden voice block arrived (emotion for the character box). */
  onVoice?: (voice: { emotion: string; text: string }) => void;
  /** Hands-free voice input may talk over a reply being read (setting voice_barge_in). */
  voiceBargeIn?: boolean;
}

type Block =
  | { kind: 'user'; key: string; text: string }
  | { kind: 'assistant'; key: string; parts: Part[]; memory?: MemoryNote };

interface Draft {
  parts: Part[];
  error: string;
}

const RESULT_PREVIEW = 600;

/** Stored messages → display blocks: everything the assistant did between two
 *  user messages (text, tool requests, tool results) becomes one block. */
function buildBlocks(messages: Message[]): Block[] {
  const blocks: Block[] = [];
  const toolParts = new Map<string, Extract<Part, { kind: 'tool' }>>();
  for (const m of messages) {
    if (m.role === 'user') {
      blocks.push({ kind: 'user', key: `m${m.id}`, text: m.content });
      continue;
    }
    if (m.role !== 'assistant' && m.role !== 'tool') continue;
    let block = blocks[blocks.length - 1];
    if (!block || block.kind !== 'assistant') {
      block = { kind: 'assistant', key: `m${m.id}`, parts: [] };
      blocks.push(block);
    }
    const meta = (m.meta ?? {}) as Record<string, unknown>;
    if (m.role === 'assistant') {
      if ('memory' in meta) block.memory = meta.memory as MemoryNote;
      if (m.content.trim()) block.parts.push({ kind: 'text', text: m.content });
      const calls = (meta.tool_calls ?? []) as { id: string; function: { name: string; arguments: string } }[];
      for (const c of calls) {
        let args: unknown = c.function.arguments;
        try { args = JSON.parse(c.function.arguments || '{}'); } catch { /* keep raw */ }
        const [server, ...rest] = c.function.name.split('__');
        const part: Extract<Part, { kind: 'tool' }> = {
          kind: 'tool', id: c.id, name: c.function.name, server: rest.length ? server : null,
          tool: rest.join('__') || c.function.name, args,
        };
        toolParts.set(c.id, part);
        block.parts.push(part);
      }
    } else {
      const part = toolParts.get(String(meta.tool_call_id ?? ''));
      if (part) {
        const ok = meta.ok !== false && !m.content.startsWith('[錯誤]');
        const text = m.content.replace(/^\[錯誤\] /, '');
        part.result = { ok, summary: text.length > RESULT_PREVIEW ? text.slice(0, RESULT_PREVIEW) + '…' : text };
      }
    }
  }
  return blocks.filter((b) => b.kind === 'user' || b.parts.length > 0);
}

/** Apply one streamed event to the live draft. */
function applyEvent(parts: Part[], event: ChatEvent): Part[] {
  const next = parts.slice();
  const last = next[next.length - 1];
  switch (event.type) {
    case 'token':
      if (last?.kind === 'text') next[next.length - 1] = { ...last, text: last.text + event.text };
      else next.push({ kind: 'text', text: event.text });
      return next;
    case 'thinking':
      if (last?.kind === 'thinking') next[next.length - 1] = { ...last, text: last.text + event.text };
      else next.push({ kind: 'thinking', text: event.text });
      return next;
    case 'tool_call':
      next.push({
        kind: 'tool', id: event.call.id, name: event.call.name, server: event.call.server,
        tool: event.call.tool, args: event.call.arguments,
      });
      return next;
    case 'confirm_request':
      return next.map((p) => (p.kind === 'tool' && p.id === event.id
        ? { ...p, confirm: { reason: event.reason, description: event.description, state: 'pending' } }
        : p));
    case 'tool_result':
      return next.map((p) => {
        if (p.kind !== 'tool' || p.id !== event.id) return p;
        // An unanswered card whose tool finished (timeout / stopped) is no longer actionable.
        const confirm = p.confirm && p.confirm.state === 'pending' ? { ...p.confirm, state: 'expired' as const } : p.confirm;
        return { ...p, confirm, result: { ok: event.ok, summary: event.summary } };
      });
    default:
      return parts;
  }
}

// While a reply's memory is still being tidied, re-read the thread this often.
const MEMORY_POLL_MS = 1500;
const MEMORY_POLL_MAX = 40;

export default function ChatView({ conversationId, onCreated, onActivity, onOpenMemory, onVoice, voiceBargeIn = false }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [pendingUser, setPendingUser] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState('');
  const abortRef = useRef<AbortController | null>(null);
  // Latest handler, so a reply streamed from an older `send` still reaches it.
  const onVoiceRef = useRef(onVoice);
  onVoiceRef.current = onVoice;
  const createdHereRef = useRef<string | null>(null);
  const activeIdRef = useRef<string | null>(conversationId);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);
  // Bumped whenever another conversation is shown, so a reply still finishing
  // for the previous one can't write into the new view.
  const viewRef = useRef(0);

  const reload = useCallback(async (id: string, view: number) => {
    try {
      const msgs = await getMessages(id);
      if (viewRef.current === view) setMessages(msgs);
    } catch (err) {
      if (viewRef.current === view) setLoadError(err instanceof ApiError ? err.message : String(err));
    }
  }, []);

  // Load the thread when switching conversations (and stop any reply in flight).
  useEffect(() => {
    activeIdRef.current = conversationId;
    if (conversationId && conversationId === createdHereRef.current) {
      // We just created this conversation while sending; the stream owns the state.
      createdHereRef.current = null;
      return;
    }
    viewRef.current += 1;
    abortRef.current?.abort();
    stopSpeech();
    setDraft(null);
    setPendingUser(null);
    setBusy(false);
    setLoadError('');
    setMessages([]);
    stickToBottom.current = true;
    if (conversationId) reload(conversationId, viewRef.current);
  }, [conversationId, reload]);

  // Stop streaming when the view goes away.
  useEffect(() => () => { abortRef.current?.abort(); stopSpeech(); }, []);

  // 「整理記憶中…」: poll until the background write replaces the marker.
  const pollCount = useRef(0);
  const memoryPending = messages.some((m) => m.role === 'assistant'
    && (m.meta as { memory?: { pending?: boolean } } | null)?.memory?.pending === true);
  useEffect(() => {
    if (!memoryPending || busy || !conversationId) {
      pollCount.current = 0;
      return;
    }
    if (pollCount.current >= MEMORY_POLL_MAX) return;
    const view = viewRef.current;
    const timer = window.setTimeout(() => {
      pollCount.current += 1;
      reload(conversationId, view);
    }, MEMORY_POLL_MS);
    return () => window.clearTimeout(timer);
  }, [messages, memoryPending, busy, conversationId, reload]);

  // Follow the reply as it streams, unless the user scrolled up to read.
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages, draft, pendingUser]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  };

  const send = useCallback(async (text: string) => {
    stopSpeech();                       // the user is talking: stop reading the last reply
    setBusy(true);
    setLoadError('');
    stickToBottom.current = true;
    const controller = new AbortController();
    abortRef.current = controller;
    const view = viewRef.current;
    const live = () => viewRef.current === view;

    setPendingUser(text);
    setDraft({ parts: [], error: '' });
    let id = conversationId;
    let failed = '';
    try {
      if (!id) {
        const conv = await createConversation();
        id = conv.id;
        createdHereRef.current = conv.id;
        activeIdRef.current = conv.id;
        onCreated(conv);
      }
      await sendMessage(id, text, (event) => {
        if (!live()) return;
        if (event.type === 'error') failed = event.error;
        else if (event.type === 'voice') onVoiceRef.current?.(event);
        else if (event.type !== 'user_message' && event.type !== 'done') {
          setDraft((d) => ({ parts: applyEvent(d?.parts ?? [], event), error: '' }));
        }
      }, controller.signal);
    } catch (err) {
      failed = err instanceof ApiError ? err.message : String(err);
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      if (live()) {
        // The server stored everything that happened (also on stop or error):
        // show that canonical version; keep the live draft only to show an error.
        if (id) await reload(id, view);
        setPendingUser(null);
        setDraft(failed ? { parts: [], error: failed } : null);
        setBusy(false);
      }
      onActivity();
    }
  }, [conversationId, onCreated, onActivity, reload]);

  const stop = () => abortRef.current?.abort();

  // ── voice input (ui/src/voiceInput.ts → POST /stt → an ordinary message) ──
  const [micState, setMicState] = useState<MicState>('off');
  const [micMode, setMicMode] = useState<'once' | 'handsFree' | null>(null);
  const [transcribing, setTranscribing] = useState(0);
  const [micNote, setMicNote] = useState('');
  const busyRef = useRef(busy);
  busyRef.current = busy;
  const sendRef = useRef(send);
  sendRef.current = send;

  const onUtterance = useCallback(async (wav: Blob) => {
    setTranscribing((n) => n + 1);
    try {
      const text = (await transcribeSpeech(wav)).trim();
      if (!text) { setMicNote('沒聽清楚，再說一次'); return; }
      // Talking while a reply is still being written: stop it first (like 停止).
      if (busyRef.current) {
        abortRef.current?.abort();
        const until = Date.now() + 5000;
        while (busyRef.current && Date.now() < until) await new Promise((r) => setTimeout(r, 50));
      }
      sendRef.current(text);
    } catch (err) {
      setMicNote(err instanceof ApiError ? err.message : String(err));
    } finally {
      setTranscribing((n) => n - 1);
    }
  }, []);

  const micRef = useRef<Mic | null>(null);
  if (!micRef.current) {
    micRef.current = new Mic({
      onState: (s) => { setMicState(s); if (s === 'off') setMicMode(null); },
      onSpeechStart: () => stopSpeech(),           // the user talks: stop reading the reply
      onUtterance: (wav) => { void onUtterance(wav); },
      onNotice: setMicNote,
    });
  }
  useEffect(() => { micRef.current?.setOptions({ bargeIn: voiceBargeIn }); }, [voiceBargeIn]);
  useEffect(() => () => micRef.current?.stop(), []);
  useEffect(() => {
    if (!micNote) return;
    const t = window.setTimeout(() => setMicNote(''), 6000);
    return () => window.clearTimeout(t);
  }, [micNote]);

  const toggleMic = (mode: 'once' | 'handsFree') => {
    const mic = micRef.current!;
    if (mic.active) {
      const wasMode = micMode;
      mic.stop(true);                              // keep what was said so far
      if (wasMode === mode) return;
    }
    stopSpeech();
    setMicNote('');
    setMicMode(mode);
    void mic.start({ handsFree: mode === 'handsFree', bargeIn: voiceBargeIn, isPlaying: isSpeaking });
  };

  const onConfirm = async (callId: string, approve: boolean) => {
    const cid = activeIdRef.current;
    if (!cid) return;
    const mark = (state: 'sending' | 'approved' | 'denied' | 'expired') =>
      setDraft((d) => d && ({
        ...d,
        parts: d.parts.map((p) => (p.kind === 'tool' && p.id === callId && p.confirm
          ? { ...p, confirm: { ...p.confirm, state } } : p)),
      }));
    mark('sending');
    try {
      await answerConfirmation(cid, callId, approve);
      mark(approve ? 'approved' : 'denied');
    } catch {
      mark('expired');
    }
  };

  const blocks = buildBlocks(messages);
  const empty = blocks.length === 0 && !draft && !pendingUser;

  return (
    <>
      {loadError && <div className="banner"><span>{loadError}</span></div>}
      <div className="messages" ref={scrollRef} onScroll={onScroll}>
        {empty ? (
          <div className="welcome">
            <h1>有什麼可以幫你的？</h1>
            <p>問問題、查資料、整理檔案都可以。需要即時資訊時，助理會自己去查；要改動東西前會先問你。</p>
          </div>
        ) : (
          <div className="messages-inner">
            {blocks.map((b) => (b.kind === 'user'
              ? <div key={b.key} className="msg user"><div className="bubble">{b.text}</div></div>
              : <AssistantBlock key={b.key} parts={b.parts} memory={b.memory} onOpenMemory={onOpenMemory} />))}
            {pendingUser !== null && (
              <div className="msg user"><div className="bubble">{pendingUser}</div></div>
            )}
            {draft && (
              <AssistantBlock parts={draft.parts} streaming={busy} error={draft.error} onConfirm={onConfirm} />
            )}
          </div>
        )}
      </div>
      <Composer busy={busy} onSend={send} onStop={stop}
        voice={micSupported() ? {
          state: micState, mode: micMode, transcribing: transcribing > 0, note: micNote,
          onMic: () => toggleMic('once'), onHandsFree: () => toggleMic('handsFree'),
        } : undefined} />
    </>
  );
}
