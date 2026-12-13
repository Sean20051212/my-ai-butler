import { useState } from 'react';
import { ApiError, deleteMemoryItem, type MemoryChange, type MemoryNote as Note } from '../api';
import { ACTION_LABEL, SENSITIVITY_LABEL } from '../memoryLabels';

interface Props {
  note: Note | undefined;
  onOpenMemory?: () => void;
}

/** 「已更新記憶」 under a reply: what this turn remembered, with undo. */
export default function MemoryNote({ note, onOpenMemory }: Props) {
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  const [error, setError] = useState('');
  if (!note) return null;
  if ('pending' in note) return <div className="memory-note pending">整理記憶中…</div>;

  const changes = note.changes.filter((c) => !removed.has(c.id));
  const refused = note.refused ?? [];
  if (changes.length === 0 && refused.length === 0 && removed.size === 0) return null;
  const flagged = changes.filter((c) => SENSITIVITY_LABEL[c.sensitivity]);
  const preview = changes.slice(0, 2).map((c) => `${ACTION_LABEL[c.action]}${c.text}`).join('、');

  const undo = async (c: MemoryChange) => {
    setError('');
    try {
      await deleteMemoryItem(c.kind, c.id);
      setRemoved((s) => new Set(s).add(c.id));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    }
  };

  return (
    <div className="memory-note">
      {refused.length > 0 && (
        <div className="memory-refused">⚠ 沒有記住：{refused.join('、')}（這類機密不會存進記憶）</div>
      )}
      {changes.length > 0 && (
        <details>
          <summary>
            已更新記憶：{preview}{changes.length > 2 ? ` 等 ${changes.length} 項` : ''}
            {flagged.length > 0 && <span className="badge warn">含敏感資料</span>}
          </summary>
          <ul>
            {changes.map((c) => (
              <li key={c.id}>
                <span>{ACTION_LABEL[c.action]} {c.text}</span>
                {SENSITIVITY_LABEL[c.sensitivity] && <span className="badge warn">{SENSITIVITY_LABEL[c.sensitivity]}</span>}
                {c.origin === 'external' && <span className="badge">外部內容</span>}
                {(c.action === 'added' || c.action === 'linked') && (
                  <button className="link-btn" onClick={() => undo(c)}>刪除</button>
                )}
              </li>
            ))}
          </ul>
          {onOpenMemory && <button className="link-btn" onClick={onOpenMemory}>管理記憶</button>}
        </details>
      )}
      {removed.size > 0 && changes.length === 0 && <div className="note">已刪除這輪記住的內容。</div>}
      {error && <div className="msg-error">⚠ {error}</div>}
    </div>
  );
}
