import { useCallback, useEffect, useState } from 'react';
import {
  ApiError,
  deleteConversation,
  getSettings,
  listConversations,
  renameConversation,
  updateSettings,
  type Conversation,
  type Settings,
} from './api';
import ChatView from './components/ChatView';
import SettingsPage from './components/SettingsPage';
import Sidebar from './components/Sidebar';

type View = 'chat' | 'settings';

const errText = (err: unknown) => (err instanceof ApiError ? err.message : String(err));

export default function App() {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [view, setView] = useState<View>('chat');
  const [error, setError] = useState('');
  const [settings, setSettings] = useState<Settings | null>(null);
  const [petOpen, setPetOpen] = useState(false);
  // Section to scroll to when the settings page opens (e.g. from 「管理記憶」).
  const [focus, setFocus] = useState<'memory' | null>(null);

  const loadSettings = useCallback(async () => {
    try {
      setSettings(await getSettings());
    } catch (err) {
      setError(errText(err));
    }
  }, []);

  useEffect(() => { loadSettings(); }, [loadSettings]);

  // Track the Live2D character window (Electron only).
  useEffect(() => {
    if (!window.butler) return;
    window.butler.isPetOpen().then(setPetOpen).catch(() => {});
    return window.butler.onPetState(setPetOpen);
  }, []);

  const onModelChange = async (value: string) => {
    try {
      const patch: Partial<Settings> = value === 'ollama'
        ? { llm_provider: 'ollama' }
        : { llm_provider: 'cloud', active_cloud: value.slice('cloud:'.length) };
      setSettings(await updateSettings(patch));
    } catch (err) {
      setError(errText(err));
    }
  };

  const refresh = useCallback(async () => {
    try {
      setConversations(await listConversations());
    } catch (err) {
      setError(errText(err));
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const retry = () => { setError(''); refresh(); loadSettings(); };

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
        onOpenSettings={() => { setFocus(null); setView('settings'); }}
      />
      <main className="main">
        <div className="topbar">
          <div className="topbar-title">{view === 'settings' ? '設定' : active?.title ?? '新對話'}</div>
          {settings && (
            <select
              className="model-select"
              aria-label="模型"
              value={settings.llm_provider === 'cloud' && settings.active_cloud ? `cloud:${settings.active_cloud}` : 'ollama'}
              onChange={(e) => onModelChange(e.target.value)}
            >
              <option value="ollama">本地：{settings.chat_model}</option>
              {settings.cloud_providers.map((p) => (
                <option key={p.name} value={`cloud:${p.name}`}>{p.name}：{p.model}</option>
              ))}
            </select>
          )}
          {settings?.roleplay_enabled && window.butler && (
            <button
              className="btn-secondary"
              title="Live2D 角色視窗"
              onClick={() => (petOpen ? window.butler!.closePet() : window.butler!.openPet())}
            >{petOpen ? '收起角色' : '顯示角色'}</button>
          )}
        </div>
        {error && (
          <div className="banner">
            <span>{error}</span>
            <button className="btn-secondary" onClick={retry}>重試</button>
          </div>
        )}
        {view === 'chat' ? (
          <ChatView conversationId={activeId} onCreated={onCreated} onActivity={refresh}
            onOpenMemory={() => { setFocus('memory'); setView('settings'); }} />
        ) : (
          <SettingsPage settings={settings} onChange={setSettings} petOpen={petOpen} focus={focus} />
        )}
      </main>
    </div>
  );
}
