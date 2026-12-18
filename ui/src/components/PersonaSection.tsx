import { useEffect, useRef, useState } from 'react';
import {
  ApiError,
  EMOTIONS,
  activatePersona,
  createPersona,
  deletePersona,
  deletePersonaImage,
  deletePersonaLive2d,
  duplicatePersona,
  listPersonas,
  personaImageUrl,
  resetDefaultPersona,
  updatePersona,
  uploadPersonaImage,
  uploadPersonaLive2d,
  type AppearanceKind,
  type ImageSlot,
  type Persona,
  type PersonaFields,
} from '../api';

const errText = (err: unknown) => (err instanceof ApiError ? err.message : String(err));

const KIND_LABEL: Record<AppearanceKind, string> = { none: '不顯示', image: '圖片／GIF', live2d: 'Live2D' };
const SLOT_LABEL: Record<ImageSlot, string> = {
  default: '平常（必填）', neutral: '平靜', happy: '開心', angry: '生氣', sad: '難過', surprised: '驚訝', shy: '害羞',
};
const SLOTS: ImageSlot[] = ['default', ...EMOTIONS];
const LIMITS = { name: 30, text: 2000, example: 300, examples: 20 };

const EMPTY: PersonaFields = {
  name: '', personality: '', speaking_style: '', examples: [], appearance: { kind: 'none' },
};

const fieldsOf = (p: Persona): PersonaFields => ({
  name: p.name, personality: p.personality, speaking_style: p.speaking_style,
  examples: p.examples.map((e) => ({ ...e })), appearance: { kind: p.appearance.kind },
});

interface Props {
  /** Called after the active card changes (the settings object keeps its id). */
  onActiveChange: (id: string) => void;
}

/** One picture slot: preview, upload, remove. */
function ImageSlotEditor({ persona, slot, onChange, onError }: {
  persona: Persona; slot: ImageSlot; onChange: (p: Persona) => void; onError: (msg: string) => void;
}) {
  const file = persona.appearance.images?.[slot];
  const [url, setUrl] = useState('');
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!file) { setUrl(''); return; }
    let objectUrl = '';
    let alive = true;
    personaImageUrl(persona.id, slot)
      .then((u) => { objectUrl = u; if (alive) setUrl(u); else URL.revokeObjectURL(u); })
      .catch(() => alive && setUrl(''));
    return () => { alive = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [persona.id, slot, file, persona.updated_at]);

  const upload = async (f: File | undefined) => {
    if (!f) return;
    try {
      onChange(await uploadPersonaImage(persona.id, slot, f));
    } catch (err) {
      onError(errText(err));
    } finally {
      if (input.current) input.current.value = '';
    }
  };
  const remove = async () => {
    try { onChange(await deletePersonaImage(persona.id, slot)); } catch (err) { onError(errText(err)); }
  };

  return (
    <div className="persona-slot">
      <div className="persona-thumb">{url ? <img src={url} alt={SLOT_LABEL[slot]} /> : <span>無</span>}</div>
      <span className="persona-slot-label">{SLOT_LABEL[slot]}</span>
      <div className="persona-slot-actions">
        <button className="link-btn" onClick={() => input.current?.click()}>{file ? '換一張' : '上傳'}</button>
        {file && <button className="link-btn" onClick={remove}>移除</button>}
      </div>
      <input ref={input} type="file" hidden accept="image/png,image/gif,image/jpeg,image/webp"
        onChange={(e) => upload(e.target.files?.[0])} />
    </div>
  );
}

/** The card's Live2D model: upload a zip, replace or remove it. */
function Live2DEditor({ persona, onChange, onError }: {
  persona: Persona; onChange: (p: Persona) => void; onError: (msg: string) => void;
}) {
  const model = persona.appearance.live2d;
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const upload = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    try {
      onChange(await uploadPersonaLive2d(persona.id, f));
    } catch (err) {
      onError(errText(err));
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };
  const remove = async () => {
    if (!window.confirm('移除這個角色的 Live2D 模型？模型檔案會從本機的角色資料夾刪除。')) return;
    try { onChange(await deletePersonaLive2d(persona.id)); } catch (err) { onError(errText(err)); }
  };

  return (
    <div className="persona-images">
      <p className="desc">
        把整個模型資料夾壓成一個 zip 上傳（要有 .model3.json，Cubism 3 以上），最大 300 MB。
        回答的情緒會換成模型裡同名的表情（例如 happy、sad），沒有的話維持原本的表情。
        模型只存在這台電腦，請只使用你有權使用的模型。
      </p>
      <div className="btn-row">
        <span className="persona-model-name">{busy ? '上傳、檢查中…（模型比較大時要等一下）' : model ? `目前的模型：${model}` : '還沒有模型'}</span>
        <button className="btn-secondary" disabled={busy} onClick={() => input.current?.click()}>{model ? '換一個模型' : '上傳模型 zip'}</button>
        {model && <button className="btn-secondary" disabled={busy} onClick={remove}>移除</button>}
      </div>
      <input ref={input} type="file" hidden accept=".zip,application/zip"
        onChange={(e) => upload(e.target.files?.[0])} />
    </div>
  );
}

export default function PersonaSection({ onActiveChange }: Props) {
  const [data, setData] = useState<{ personas: Persona[]; active_id: string } | null>(null);
  const [loadError, setLoadError] = useState('');
  const [note, setNote] = useState<{ text: string; ok: boolean } | null>(null);
  // The card being edited: an existing one (id) or a new one (id null).
  const [editing, setEditing] = useState<{ id: string | null; fields: PersonaFields } | null>(null);
  const [saving, setSaving] = useState(false);

  const load = () => listPersonas()
    .then((d) => { setData(d); setLoadError(''); })
    .catch((err) => setLoadError(errText(err)));
  useEffect(() => { load(); }, []);

  const replace = (card: Persona) =>
    setData((d) => d && ({ ...d, personas: d.personas.map((p) => (p.id === card.id ? card : p)) }));

  const act = async (action: () => Promise<unknown>, okText: string) => {
    try {
      await action();
      setNote({ text: okText, ok: true });
    } catch (err) {
      setNote({ text: errText(err), ok: false });
    }
  };

  if (loadError) return <p className="note">讀取不到角色卡：{loadError}</p>;
  if (!data) return <p className="note">正在載入角色卡…</p>;

  const use = (p: Persona) => act(async () => {
    await activatePersona(p.id);
    setData({ ...data, active_id: p.id });
    onActiveChange(p.id);
  }, `已切換成「${p.name}」，下一句開始生效`);

  const copy = (p: Persona) => act(async () => {
    const card = await duplicatePersona(p.id);
    setData({ ...data, personas: [...data.personas, card] });
    setEditing({ id: card.id, fields: fieldsOf(card) });
  }, `已複製「${p.name}」`);

  const remove = (p: Persona) => {
    if (!window.confirm(`確定要刪除角色「${p.name}」嗎？這張角色卡和它的圖片都會刪掉，不能復原。`)) return;
    act(async () => {
      await deletePersona(p.id);
      if (editing?.id === p.id) setEditing(null);
      await load();
      if (data.active_id === p.id) onActiveChange('default');
    }, `已刪除「${p.name}」`);
  };

  const reset = () => {
    if (!window.confirm('要把「個人管家」還原成預設內容嗎？你的修改和上傳的圖片都會刪掉。')) return;
    act(async () => {
      const card = await resetDefaultPersona();
      replace(card);
      if (editing?.id === card.id) setEditing({ id: card.id, fields: fieldsOf(card) });
    }, '已還原預設角色');
  };

  const save = async () => {
    if (!editing) return;
    const f = editing.fields;
    const fields: PersonaFields = {
      ...f,
      name: f.name.trim(),
      examples: f.examples.map((e) => ({ user: e.user.trim(), reply: e.reply.trim() }))
        .filter((e) => e.user || e.reply),
    };
    if (!fields.name) { setNote({ text: '名字不能是空的。', ok: false }); return; }
    if (fields.examples.some((e) => !e.user || !e.reply)) {
      setNote({ text: '每組對話範例的兩邊都要填。', ok: false });
      return;
    }
    setSaving(true);
    try {
      if (editing.id) {
        replace(await updatePersona(editing.id, fields));
        setEditing(null);
        setNote({ text: `已儲存「${fields.name}」`, ok: true });
      } else {
        const card = await createPersona(fields);
        setData({ ...data, personas: [...data.personas, card] });
        // Stay in the editor so pictures can be added now that the card exists.
        setEditing({ id: card.id, fields: fieldsOf(card) });
        setNote({ text: `已新增「${card.name}」${card.appearance.kind === 'image' ? '，現在可以上傳圖片' : ''}`, ok: true });
      }
    } catch (err) {
      setNote({ text: errText(err), ok: false });
    } finally {
      setSaving(false);
    }
  };

  const set = (patch: Partial<PersonaFields>) => setEditing((e) => e && ({ ...e, fields: { ...e.fields, ...patch } }));
  const setExample = (i: number, key: 'user' | 'reply', value: string) =>
    set({ examples: editing!.fields.examples.map((e, j) => (j === i ? { ...e, [key]: value } : e)) });

  const editedCard = editing?.id ? data.personas.find((p) => p.id === editing.id) : undefined;

  return (
    <>
      <ul className="mem-list persona-list">
        {data.personas.map((p) => (
          <li key={p.id}>
            <div className="mem-main">
              <span className="mem-text">{p.name}</span>
              {p.id === data.active_id && <span className="badge ok">使用中</span>}
              {p.builtin && <span className="badge">預設</span>}
              {p.builtin && p.modified && <span className="badge muted">已修改</span>}
              {p.appearance.kind !== 'none' && <span className="badge">{KIND_LABEL[p.appearance.kind]}</span>}
            </div>
            {p.personality && <div className="mem-sub">{p.personality.slice(0, 80)}{p.personality.length > 80 ? '…' : ''}</div>}
            <div className="mem-actions">
              {p.id !== data.active_id && <button className="link-btn" onClick={() => use(p)}>使用</button>}
              <button className="link-btn" onClick={() => setEditing({ id: p.id, fields: fieldsOf(p) })}>編輯</button>
              <button className="link-btn" onClick={() => copy(p)}>複製</button>
              {p.builtin
                ? p.modified && <button className="link-btn" onClick={reset}>還原預設</button>
                : <button className="link-btn danger" onClick={() => remove(p)}>刪除</button>}
            </div>
          </li>
        ))}
      </ul>

      {editing ? (
        <div className="form-grid persona-editor">
          <h4>{editing.id ? `編輯「${editedCard?.name ?? editing.fields.name}」` : '新增角色'}</h4>
          <label>名字（助理的自稱）
            <input type="text" maxLength={LIMITS.name} value={editing.fields.name}
              onChange={(e) => set({ name: e.target.value })} placeholder="例：小葵" />
          </label>
          <label>個性
            <textarea rows={4} maxLength={LIMITS.text} value={editing.fields.personality}
              onChange={(e) => set({ personality: e.target.value })}
              placeholder="例：沉穩可靠、有點幽默，會主動提醒期限但不嘮叨。" />
          </label>
          <label>說話方式
            <textarea rows={3} maxLength={LIMITS.text} value={editing.fields.speaking_style}
              onChange={(e) => set({ speaking_style: e.target.value })}
              placeholder="例：台灣口語，稱呼使用者「你」，簡單的事一兩句講完。" />
          </label>

          <div className="persona-examples">
            <span>對話範例（讓角色學語氣和長短，最多 {LIMITS.examples} 組）</span>
            {editing.fields.examples.map((ex, i) => (
              <div className="persona-example" key={i}>
                <input type="text" maxLength={LIMITS.example} value={ex.user} placeholder="使用者說"
                  onChange={(e) => setExample(i, 'user', e.target.value)} />
                <input type="text" maxLength={LIMITS.example} value={ex.reply} placeholder="角色回答"
                  onChange={(e) => setExample(i, 'reply', e.target.value)} />
                <button className="icon-btn" title="移除這組" onClick={() =>
                  set({ examples: editing.fields.examples.filter((_, j) => j !== i) })}>✕</button>
              </div>
            ))}
            {editing.fields.examples.length < LIMITS.examples && (
              <button className="link-btn" onClick={() =>
                set({ examples: [...editing.fields.examples, { user: '', reply: '' }] })}>＋ 新增一組</button>
            )}
          </div>

          <label>外觀（主視窗右上角的角色小框）
            <select value={editing.fields.appearance.kind}
              onChange={(e) => set({ appearance: { kind: e.target.value as AppearanceKind } })}>
              {(Object.keys(KIND_LABEL) as AppearanceKind[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
            </select>
          </label>
          {editing.fields.appearance.kind === 'image' && (
            editedCard ? (
              <div className="persona-images">
                <p className="desc">PNG、GIF、JPG 或 WebP，每張最多 10 MB。各種情緒的圖可以不放，沒有的話用「平常」那張。上傳後立即生效。</p>
                <div className="persona-slots">
                  {SLOTS.map((slot) => (
                    <ImageSlotEditor key={slot} persona={editedCard} slot={slot} onChange={replace}
                      onError={(msg) => setNote({ text: msg, ok: false })} />
                  ))}
                </div>
              </div>
            ) : <p className="note">先按「儲存」建立角色，就能上傳圖片。</p>
          )}
          {editing.fields.appearance.kind === 'live2d' && (
            editedCard ? (
              <Live2DEditor persona={editedCard} onChange={replace}
                onError={(msg) => setNote({ text: msg, ok: false })} />
            ) : <p className="note">先按「儲存」建立角色，就能上傳模型。</p>
          )}

          <div className="btn-row">
            <button className="btn-secondary" onClick={() => setEditing(null)}>{editing.id ? '關閉' : '取消'}</button>
            <button className="send-btn" disabled={saving} onClick={save}>{saving ? '儲存中…' : '儲存'}</button>
          </div>
        </div>
      ) : (
        <div className="btn-row">
          <button className="btn-secondary" onClick={() => setEditing({ id: null, fields: { ...EMPTY, examples: [] } })}>＋ 新增角色</button>
        </div>
      )}
      {note && <p className={note.ok ? 'note' : 'note msg-error'}>{note.text}</p>}
    </>
  );
}
