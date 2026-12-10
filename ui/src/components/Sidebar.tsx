import { useState } from 'react';
import type { Conversation } from '../api';

interface Props {
  conversations: Conversation[];
  activeId: string | null;
  view: 'chat' | 'settings';
  onNew: () => void;
  onSelect: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onOpenSettings: () => void;
}

export default function Sidebar(props: Props) {
  const { conversations, activeId, view } = props;
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');

  const startRename = (c: Conversation) => {
    setEditingId(c.id);
    setDraft(c.title);
  };

  const commitRename = () => {
    if (editingId && draft.trim()) props.onRename(editingId, draft.trim());
    setEditingId(null);
  };

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <button className="btn-primary" onClick={props.onNew}>＋ 新對話</button>
      </div>

      <nav className="conv-list" aria-label="對話列表">
        {conversations.length === 0 && <div className="empty-hint">還沒有對話，從右邊開始聊吧。</div>}
        {conversations.map((c) => {
          const active = view === 'chat' && c.id === activeId;
          return (
            <div
              key={c.id}
              className={'conv-item' + (active ? ' active' : '')}
              onClick={() => editingId !== c.id && props.onSelect(c.id)}
              title={c.title}
            >
              {editingId === c.id ? (
                <input
                  className="conv-rename"
                  autoFocus
                  value={draft}
                  maxLength={200}
                  onChange={(e) => setDraft(e.target.value)}
                  onBlur={commitRename}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing) return;
                    if (e.key === 'Enter') commitRename();
                    if (e.key === 'Escape') setEditingId(null);
                  }}
                  onClick={(e) => e.stopPropagation()}
                />
              ) : (
                <>
                  <span className="conv-title">{c.title}</span>
                  <span className="conv-actions">
                    <button
                      className="icon-btn"
                      title="重新命名"
                      onClick={(e) => { e.stopPropagation(); startRename(c); }}
                    >✎</button>
                    <button
                      className="icon-btn"
                      title="刪除"
                      onClick={(e) => {
                        e.stopPropagation();
                        if (window.confirm(`確定要刪除「${c.title}」嗎？刪除後無法復原。`)) props.onDelete(c.id);
                      }}
                    >🗑</button>
                  </span>
                </>
              )}
            </div>
          );
        })}
      </nav>

      <div className="sidebar-foot">
        <button className="foot-btn" onClick={props.onOpenSettings}>⚙ 設定</button>
      </div>
    </aside>
  );
}
