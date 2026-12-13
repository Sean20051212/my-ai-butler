import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react';
import {
  ApiError,
  clearMemory,
  deleteEntity,
  deleteEpisode,
  deleteFact,
  deleteRelation,
  editEntity,
  editEpisode,
  editFact,
  exportMemory,
  getMemory,
  invalidateFact,
  updateSettings,
  type MemoryData,
  type MemoryEntity,
  type MemoryFact,
  type Settings,
} from '../api';
import { CATEGORY_LABEL, ORIGIN_LABEL, SENSITIVITY_LABEL, localDate } from '../memoryLabels';

type Tab = 'about' | 'ongoing' | 'things' | 'timeline';
const TABS: [Tab, string][] = [['about', '關於你'], ['ongoing', '進行中'], ['things', '人事物與關聯'], ['timeline', '時間線']];

interface Props {
  settings: Settings;
  onSettings: (s: Settings) => void;
}

const errText = (err: unknown) => (err instanceof ApiError ? err.message : String(err));

/** Badges shared by every row: sensitivity, outside content, no longer true. */
function Badges({ sensitivity, origin, invalid }: { sensitivity: MemoryFact['sensitivity']; origin: string; invalid?: string | null }) {
  return (
    <>
      {SENSITIVITY_LABEL[sensitivity] && <span className="badge warn">{SENSITIVITY_LABEL[sensitivity]}</span>}
      {origin === 'external' && <span className="badge" title="從網頁、信件或檔案整理來的，不是你說的">外部內容</span>}
      {invalid && <span className="badge muted">{localDate(invalid)} 起不成立</span>}
    </>
  );
}

/** A text that turns into an input box while editing. */
function EditableText({ value, onSave, multiline }: { value: string; onSave: (v: string) => Promise<void>; multiline?: boolean }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(value);
  const saving = useRef(false);    // Enter saves, then the blur that follows must not save again
  useEffect(() => setText(value), [value]);
  if (!editing) {
    return <span className="mem-text" onDoubleClick={() => { saving.current = false; setEditing(true); }} title="按兩下修改">{value}</span>;
  }
  const save = async () => {
    if (saving.current) return;
    saving.current = true;
    if (text.trim() && text.trim() !== value) await onSave(text.trim());
    setEditing(false);
  };
  const props = {
    value: text, autoFocus: true, className: 'mem-input',
    onChange: (e: { target: { value: string } }) => setText(e.target.value),
    onKeyDown: (e: KeyboardEvent) => {
      if (e.key === 'Escape') { saving.current = true; setText(value); setEditing(false); }
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); save(); }
    },
    onBlur: save,
  };
  return multiline ? <textarea rows={2} {...props} /> : <input type="text" {...props} />;
}

export default function MemorySection({ settings, onSettings }: Props) {
  const [data, setData] = useState<MemoryData | null>(null);
  const [tab, setTab] = useState<Tab>('about');
  const [note, setNote] = useState<{ text: string; ok: boolean } | null>(null);
  const [showInvalid, setShowInvalid] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await getMemory());
    } catch (err) {
      setNote({ text: errText(err), ok: false });
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const act = async (action: () => Promise<unknown>, okText?: string) => {
    try {
      await action();
      if (okText) setNote({ text: okText, ok: true });
      await load();
    } catch (err) {
      setNote({ text: errText(err), ok: false });
    }
  };

  const saveSetting = async (patch: Partial<Settings>, okText: string) => {
    try {
      onSettings(await updateSettings(patch));
      setNote({ text: okText, ok: true });
    } catch (err) {
      setNote({ text: errText(err), ok: false });
    }
  };

  const download = async () => {
    try {
      const blob = await exportMemory();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `memory-${localDate(new Date().toISOString())}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setNote({ text: errText(err), ok: false });
    }
  };

  const clearAll = () => {
    if (window.confirm('確定要清除全部記憶？這個動作不能復原（可以先按「匯出」備份）。')) {
      act(clearMemory, '已清除全部記憶');
    }
  };

  const entities = data?.entities ?? [];
  const byId = new Map(entities.map((e) => [e.id, e]));
  const facts = (data?.facts ?? []).filter((f) => showInvalid || !f.invalid_at);
  const aboutFacts = facts.filter((f) => !f.entity_id);
  const factsOf = (id: string) => facts.filter((f) => f.entity_id === id);
  const relationsOf = (id: string) => (data?.relations ?? []).filter((r) => !r.invalid_at && (r.src_id === id || r.dst_id === id));

  const factRow = (f: MemoryFact) => (
    <li key={f.id} className={f.invalid_at ? 'invalid' : ''}>
      <div className="mem-main">
        <span className="badge muted">{CATEGORY_LABEL[f.category]}</span>
        <EditableText value={f.content} onSave={(v) => act(() => editFact(f.id, { content: v }))} />
        <Badges sensitivity={f.sensitivity} origin={f.origin} invalid={f.invalid_at} />
      </div>
      <div className="mem-actions">
        {f.sensitivity === 'sensitive' && (
          <button className="link-btn" onClick={() => act(() => editFact(f.id, { sensitivity: 'none' }))}>不算敏感</button>
        )}
        {f.sensitivity === 'none' && (
          <button className="link-btn" onClick={() => act(() => editFact(f.id, { sensitivity: 'sensitive' }))}>標成敏感</button>
        )}
        {!f.invalid_at && <button className="link-btn" onClick={() => act(() => invalidateFact(f.id))}>不再成立</button>}
        <button className="link-btn danger" onClick={() => act(() => deleteFact(f.id))}>刪除</button>
      </div>
    </li>
  );

  const entityRow = (e: MemoryEntity, withDetail: boolean) => (
    <li key={e.id}>
      <div className="mem-main">
        <span className="badge muted">{e.kind}</span>
        <EditableText value={e.name} onSave={(v) => act(() => editEntity(e.id, { name: v }))} />
        {e.aliases.length > 0 && <small>（{e.aliases.join('、')}）</small>}
        {e.status === 'ongoing' && e.due_at && <span className="badge">期限 {localDate(e.due_at)}</span>}
        {e.status === 'done' && <span className="badge muted">已完成</span>}
        {e.status === 'cancelled' && <span className="badge muted">已取消</span>}
        <Badges sensitivity={e.sensitivity} origin={e.origin} />
      </div>
      {e.summary && <div className="mem-sub"><EditableText value={e.summary} onSave={(v) => act(() => editEntity(e.id, { summary: v }))} multiline /></div>}
      {withDetail && (
        <>
          {factsOf(e.id).length > 0 && <ul className="mem-facts">{factsOf(e.id).map(factRow)}</ul>}
          {relationsOf(e.id).map((r) => (
            <div key={r.id} className="mem-sub">
              {r.src_id === e.id ? `${r.rel} ${byId.get(r.dst_id)?.name ?? '?'}` : `${byId.get(r.src_id)?.name ?? '?'} ${r.rel} 它`}
              {r.origin === 'external' && <span className="badge">外部內容</span>}
              <button className="link-btn danger" onClick={() => act(() => deleteRelation(r.id))}>刪除關聯</button>
            </div>
          ))}
        </>
      )}
      <div className="mem-actions">
        {e.status === 'ongoing' && <button className="link-btn" onClick={() => act(() => editEntity(e.id, { status: 'done' }))}>完成</button>}
        {(e.status === 'done' || e.status === 'cancelled') && (
          <button className="link-btn" onClick={() => act(() => editEntity(e.id, { status: 'ongoing' }))}>重新進行</button>
        )}
        {!e.status && <button className="link-btn" onClick={() => act(() => editEntity(e.id, { status: 'ongoing' }))}>設成進行中</button>}
        <button className="link-btn danger" onClick={() => {
          if (window.confirm(`刪除「${e.name}」？它的事實和關聯也會一起刪除。`)) act(() => deleteEntity(e.id));
        }}>刪除</button>
      </div>
    </li>
  );

  const status = data?.status;
  const ongoing = entities.filter((e) => e.status === 'ongoing');
  const empty = <li><span className="note">還沒有內容。</span></li>;

  return (
    <section className="card" id="memory-section">
      <h3>記憶</h3>
      <p className="desc">
        助理會在每次回答後整理值得記住的事（回答下方會顯示「已更新記憶」），之後的對話會參考。
        記憶只存在這台電腦；密碼、API key 這類機密不會被記住。按兩下文字可以直接修改。
      </p>
      {note && <p className={`note ${note.ok ? 'ok' : 'err'}`}>{note.text}</p>}
      <div className="row">
        <label htmlFor="memory">長期記憶</label>
        <input id="memory" type="checkbox" className="switch" checked={settings.memory_enabled}
          onChange={(e) => saveSetting({ memory_enabled: e.target.checked }, e.target.checked ? '已開啟記憶' : '已暫停記憶：不會讀取，也不會寫入')} />
      </div>
      <div className="row">
        <label htmlFor="memory-llm">整理記憶的模型</label>
        <select id="memory-llm" value={settings.memory_llm ?? 'chat'}
          onChange={(e) => saveSetting({ memory_llm: e.target.value as Settings['memory_llm'] }, '已更新')}>
          <option value="chat">跟聊天同一個模型</option>
          <option value="local">固定用本地模型（{settings.chat_model}）</option>
        </select>
      </div>
      {status && (
        <p className="desc">
          向量搜尋：{status.vector_search
            ? `${status.vector_search.model}（${status.vector_search.remote ? '外部服務，送出前會遮蔽個資' : '本機'}）`
            : '停用（只用名稱比對）'}
          {status.legacy_active && '。新記憶還是空的，目前先參考舊的筆記記憶。'}
        </p>
      )}

      <div className="tabs" role="tablist">
        {TABS.map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key}
            className={`tab ${tab === key ? 'active' : ''}`} onClick={() => setTab(key)}>{label}</button>
        ))}
        <label className="tab-option">
          <input type="checkbox" checked={showInvalid} onChange={(e) => setShowInvalid(e.target.checked)} /> 顯示不再成立的
        </label>
      </div>

      {!data ? <p className="note">正在載入…</p> : (
        <ul className="mem-list">
          {tab === 'about' && (aboutFacts.length ? aboutFacts.map(factRow) : empty)}
          {tab === 'ongoing' && (ongoing.length ? ongoing.map((e) => entityRow(e, true)) : empty)}
          {tab === 'things' && (entities.length ? entities.map((e) => entityRow(e, true)) : empty)}
          {tab === 'timeline' && (data.episodes.length ? [...data.episodes].reverse().map((ep) => (
            <li key={ep.id}>
              <div className="mem-main">
                <span className="badge muted">{localDate(ep.ended_at)}</span>
                <EditableText value={ep.summary} onSave={(v) => act(() => editEpisode(ep.id, v))} multiline />
                <Badges sensitivity={ep.sensitivity} origin={ep.origin} />
              </div>
              {ep.entity_ids.length > 0 && (
                <div className="mem-sub">提到：{ep.entity_ids.map((id) => byId.get(id)?.name).filter(Boolean).join('、')}</div>
              )}
              <div className="mem-actions">
                <button className="link-btn danger" onClick={() => act(() => deleteEpisode(ep.id))}>刪除</button>
              </div>
            </li>
          )) : empty)}
        </ul>
      )}

      <div className="btn-row">
        <button className="btn-secondary" onClick={load}>重新整理</button>
        <button className="btn-secondary" onClick={download}>匯出</button>
        <button className="btn-secondary btn-danger" onClick={clearAll}>清除全部</button>
      </div>
      <p className="desc">{ORIGIN_LABEL.external}：從網頁、信件或檔案整理來的內容，助理會當成參考資料，不會當成你說的話。</p>
    </section>
  );
}
