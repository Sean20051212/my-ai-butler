import { useCallback, useEffect, useState } from 'react';
import {
  ApiError,
  deleteConversation,
  listConversations,
  renameConversation,
  type Conversation,
} from './api';
import ChatView from './components/ChatView';
import Sidebar from './components/Sidebar';

type View = 'chat' | 'settings';

const errText = (err: unknown) => (err instanceof ApiError ? err.message : String(err));

export default function App() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [view, setView] = useState<View>('chat');
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      setConversations(await listConversations());
      setError('');
    } catch (err) {
      setError(errText(err));
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const onCreated = useCallback((conv: Conversation) => {
    setConversations((list) => [conv, ...list.filter((c) => c.id !== conv.id)]);
    setActiveId(conv.id);
  }, []);

  const onRename = async (id: string, title: string) => {
    try {
      const updated = await renameConversation(id, title);
      setConversations((list) => list.map((c) => (c.id === id ? updated : c)));
    } catch (err) {
      setError(errText(err));
    }
  };

  const onDelete = async (id: string) => {
    try {
      await deleteConversation(id);
      setConversations((list) => list.filter((c) => c.id !== id));
      if (activeId === id) setActiveId(null);
    } catch (err) {
      setError(errText(err));
    }
  };

  const active = conversations.find((c) => c.id === activeId);

  return (
    <div className="app">
      <Sidebar
        conversations={conversations}
        activeId={activeId}
        view={view}
        onNew={() => { setActiveId(null); setView('chat'); }}
        onSelect={(id) => { setActiveId(id); setView('chat'); }}
        onRename={onRename}
        onDelete={onDelete}
        onOpenSettings={() => setView('settings')}
      />
      <main className="main">
        <div className="topbar">
          <div className="topbar-title">{view === 'settings' ? '設定' : active?.title ?? '新對話'}</div>
        </div>
        {error && (
          <div className="banner">
            <span>{error}</span>
            <button className="btn-secondary" onClick={refresh}>重試</button>
          </div>
        )}
        {view === 'chat' ? (
          <ChatView conversationId={activeId} onCreated={onCreated} onActivity={refresh} />
        ) : (
          <div className="settings"><div className="settings-inner"><h2>設定</h2></div></div>
        )}
      </main>
    </div>
  );
}
