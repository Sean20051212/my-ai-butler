import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ApiError,
  createConversation,
  getMessages,
  sendMessage,
  type Conversation,
  type Message,
} from '../api';
import Composer from './Composer';
import Markdown from './Markdown';

interface Props {
  conversationId: string | null;
  /** A conversation was created by sending the first message of a new chat. */
  onCreated: (conv: Conversation) => void;
  /** Something changed that affects the list (title, ordering). */
  onActivity: () => void;
}

// Tool traffic (tool results, assistant turns that only requested tools) is not
// shown as chat bubbles; the step view for it comes with the agent loop UI.
const isVisible = (m: Message) =>
  (m.role === 'user' || m.role === 'assistant') && m.content.trim() !== '';

interface Draft {
  text: string;
  error: string;
}

export default function ChatView({ conversationId, onCreated, onActivity }: Props) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState('');
  const abortRef = useRef<AbortController | null>(null);
  const createdHereRef = useRef<string | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const stickToBottom = useRef(true);
  // Bumped whenever another conversation is shown, so a reply still finishing
  // for the previous one can't write into the new view.
  const viewRef = useRef(0);

  // Load the thread when switching conversations (and stop any reply in flight).
  useEffect(() => {
    if (conversationId && conversationId === createdHereRef.current) {
      // We just created this conversation while sending; the stream owns the state.
      createdHereRef.current = null;
      return;
    }
    viewRef.current += 1;
    abortRef.current?.abort();
    setDraft(null);
    setBusy(false);
    setLoadError('');
    setMessages([]);
    stickToBottom.current = true;
    if (!conversationId) return;

    let cancelled = false;
    getMessages(conversationId)
      .then((msgs) => { if (!cancelled) setMessages(msgs); })
      .catch((err) => { if (!cancelled) setLoadError(err instanceof ApiError ? err.message : String(err)); });
    return () => { cancelled = true; };
  }, [conversationId]);

  // Stop streaming when the view goes away.
  useEffect(() => () => abortRef.current?.abort(), []);

  // Follow the reply as it streams, unless the user scrolled up to read.
  useEffect(() => {
    const el = scrollRef.current;
    if (el && stickToBottom.current) el.scrollTop = el.scrollHeight;
  }, [messages, draft]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
  };

  const send = useCallback(async (text: string) => {
    setBusy(true);
    setLoadError('');
    stickToBottom.current = true;
    const controller = new AbortController();
    abortRef.current = controller;
    const view = viewRef.current;
    const live = () => viewRef.current === view;

    const tempId = -Date.now();
    setMessages((m) => [...m, {
      id: tempId, conversation_id: conversationId ?? '', role: 'user', content: text,
      created_at: new Date().toISOString(),
    }]);
    setDraft({ text: '', error: '' });

    let reply = '';
    let finished = false;
    try {
      let id = conversationId;
      if (!id) {
        const conv = await createConversation();
        id = conv.id;
        createdHereRef.current = conv.id;
        onCreated(conv);
      }
      await sendMessage(id, text, (event) => {
        if (!live()) return;
        switch (event.type) {
          case 'user_message':
            setMessages((m) => m.map((x) => (x.id === tempId ? event.message : x)));
            break;
          case 'token':
            reply += event.text;
            setDraft({ text: reply, error: '' });
            break;
          case 'done':
            finished = true;
            setMessages((m) => [...m, event.message]);
            setDraft(null);
            break;
          case 'error':
            finished = true;
            setDraft({ text: reply, error: event.error });
            break;
          default:
            break; // emotion: used by the character window, not the chat view
        }
      }, controller.signal);
    } catch (err) {
      finished = true;
      if (live()) setDraft({ text: reply, error: err instanceof ApiError ? err.message : String(err) });
    } finally {
      if (!finished && live()) {
        // Stopped by the user: the backend kept the partial reply; show it as a message.
        setDraft(null);
        if (reply.trim()) {
          setMessages((m) => [...m, {
            id: -Date.now() - 1, conversation_id: conversationId ?? '', role: 'assistant',
            content: reply, created_at: new Date().toISOString(),
          }]);
        }
      }
      if (abortRef.current === controller) abortRef.current = null;
      if (live()) setBusy(false);
      onActivity();
    }
  }, [conversationId, onCreated, onActivity]);

  const stop = () => abortRef.current?.abort();

  const empty = messages.length === 0 && !draft;

  return (
    <>
      {loadError && <div className="banner"><span>{loadError}</span></div>}
      <div className="messages" ref={scrollRef} onScroll={onScroll}>
        {empty ? (
          <div className="welcome">
            <h1>有什麼可以幫你的？</h1>
            <p>問問題、整理想法、寫東西都可以。之後也能幫你查信、排行程、操作電腦。</p>
          </div>
        ) : (
          <div className="messages-inner">
            {messages.filter(isVisible).map((m) => (
              <div key={m.id} className={`msg ${m.role}`}>
                <div className="bubble">
                  {m.role === 'assistant' ? <Markdown text={m.content} /> : m.content}
                </div>
              </div>
            ))}
            {draft && (
              <div className="msg assistant">
                <div className="bubble">
                  {draft.text
                    ? <div className={draft.error ? '' : 'cursor'}><Markdown text={draft.text} /></div>
                    : !draft.error && <span className="thinking cursor">思考中</span>}
                  {draft.error && <div className="msg-error">⚠ {draft.error}</div>}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
      <Composer busy={busy} onSend={send} onStop={stop} />
    </>
  );
}
