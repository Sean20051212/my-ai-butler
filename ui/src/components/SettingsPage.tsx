import { useEffect, useState } from 'react';
import {
  ApiError,
  addCloudProvider,
  deleteCloudProvider,
  updateSettings,
  type Settings,
} from '../api';

interface Props {
  settings: Settings | null;
  onChange: (s: Settings) => void;
  petOpen: boolean;
}

const errText = (err: unknown) => (err instanceof ApiError ? err.message : String(err));
const inElectron = typeof window !== 'undefined' && !!window.butler;

export default function SettingsPage({ settings, onChange, petOpen }: Props) {
  const [note, setNote] = useState<{ text: string; ok: boolean } | null>(null);
  const [localModel, setLocalModel] = useState(settings?.chat_model ?? '');
  const [form, setForm] = useState({ name: '', base_url: '', model: '', api_key: '' });
  const [showForm, setShowForm] = useState(false);

  useEffect(() => { setLocalModel(settings?.chat_model ?? ''); }, [settings?.chat_model]);

  if (!settings) {
    return <div className="settings"><div className="settings-inner"><h2>設定</h2><p className="note">正在載入設定…</p></div></div>;
  }

  const run = async (action: () => Promise<Settings>, okText: string) => {
    try {
      onChange(await action());
      setNote({ text: okText, ok: true });
    } catch (err) {
      setNote({ text: errText(err), ok: false });
    }
  };

  const toggleRoleplay = async (on: boolean) => {
    await run(() => updateSettings({ roleplay_enabled: on }), on ? '已開啟角色扮演' : '已關閉角色扮演');
    if (!inElectron) return;
    try {
      if (on) await window.butler!.openPet();
      else await window.butler!.closePet();
    } catch {
      /* window bridge unavailable; the setting itself is saved */
    }
  };

  const saveCloud = async () => {
    const f = {
      name: form.name.trim(), base_url: form.base_url.trim(),
      model: form.model.trim(), api_key: form.api_key.trim(),
    };
    if (!f.name || !f.base_url || !f.model || !f.api_key) {
      setNote({ text: '四個欄位都要填。', ok: false });
      return;
    }
    await run(async () => {
      await addCloudProvider(f);
      return updateSettings({ llm_provider: 'cloud' });
    }, `已新增並切換到「${f.name}」`);
    setForm({ name: '', base_url: '', model: '', api_key: '' });
    setShowForm(false);
  };

  return (
    <div className="settings">
      <div className="settings-inner">
        <h2>設定</h2>
        {note && <p className={`note ${note.ok ? 'ok' : 'err'}`}>{note.text}</p>}

        <section className="card">
          <h3>模型</h3>
          <p className="desc">本地模型免費、資料不離開電腦；外部模型比較聰明，但會把對話送到該服務並產生費用。</p>
          <div className="row">
            <label htmlFor="llm-mode">使用</label>
            <select
              id="llm-mode"
              value={settings.llm_provider}
              onChange={(e) => run(
                () => updateSettings({ llm_provider: e.target.value as Settings['llm_provider'] }),
                '已切換模型',
              )}
            >
              <option value="ollama">本地模型（Ollama）</option>
              <option value="cloud" disabled={settings.cloud_providers.length === 0}>外部模型</option>
            </select>
          </div>
          <div className="row">
            <label htmlFor="local-model">本地模型名稱</label>
            <span style={{ display: 'flex', gap: 8 }}>
              <input id="local-model" type="text" value={localModel} onChange={(e) => setLocalModel(e.target.value)} />
              <button
                className="btn-secondary"
                disabled={!localModel.trim() || localModel.trim() === settings.chat_model}
                onClick={() => run(() => updateSettings({ chat_model: localModel.trim() }), '已更新本地模型')}
              >儲存</button>
            </span>
          </div>

          <h3 style={{ marginTop: 12 }}>外部模型</h3>
          <p className="desc">任何 OpenAI 相容的 API 都可以，例如 OpenAI、DeepSeek、OpenRouter。API key 只存在這台電腦。</p>
          <ul className="provider-list">
            {settings.cloud_providers.length === 0 && <li><span className="note">還沒有外部模型。</span></li>}
            {settings.cloud_providers.map((p) => (
              <li key={p.name}>
                <input
                  type="radio"
                  name="active-cloud"
                  className="switch"
                  checked={settings.active_cloud === p.name}
                  onChange={() => run(() => updateSettings({ active_cloud: p.name, llm_provider: 'cloud' }), `已切換到「${p.name}」`)}
                  aria-label={`使用 ${p.name}`}
                />
                <span>{p.name} <small>{p.model} · {p.base_url}</small></span>
                <button
                  className="btn-secondary btn-danger"
                  onClick={() => {
                    if (window.confirm(`刪除外部模型「${p.name}」？它的 API key 也會一起刪掉。`)) {
                      run(() => deleteCloudProvider(p.name), `已刪除「${p.name}」`);
                    }
                  }}
                >刪除</button>
              </li>
            ))}
          </ul>
          {showForm ? (
            <div className="form-grid">
              <input type="text" placeholder="名稱（例：deepseek）" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
              <input type="text" placeholder="API 網址（例：https://api.deepseek.com/v1）" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
              <input type="text" placeholder="模型（例：deepseek-chat）" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} />
              <input type="password" placeholder="API key" autoComplete="off" value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value })} />
              <div className="btn-row">
                <button className="btn-secondary" onClick={() => setShowForm(false)}>取消</button>
                <button className="send-btn" onClick={saveCloud}>儲存並使用</button>
              </div>
            </div>
          ) : (
            <div className="btn-row"><button className="btn-secondary" onClick={() => setShowForm(true)}>＋ 新增外部模型</button></div>
          )}
        </section>

        <section className="card">
          <h3>角色扮演</h3>
          <p className="desc">關閉時是一般助理。開啟後會用角色設定說話，並打開 Live2D 角色視窗（語音、表情在角色視窗裡）。</p>
          <div className="row">
            <label htmlFor="roleplay">開啟角色扮演</label>
            <input id="roleplay" type="checkbox" className="switch" checked={settings.roleplay_enabled}
              onChange={(e) => toggleRoleplay(e.target.checked)} />
          </div>
          {settings.roleplay_enabled && (
            <>
              <div className="row">
                <span>角色視窗</span>
                {inElectron ? (
                  <button className="btn-secondary" onClick={() => (petOpen ? window.butler!.closePet() : window.butler!.openPet())}>
                    {petOpen ? '關閉角色視窗' : '開啟角色視窗'}
                  </button>
                ) : <span className="note">只能在桌面程式裡開啟</span>}
              </div>
              <div className="row">
                <label htmlFor="proactive">角色會主動找你聊天</label>
                <input id="proactive" type="checkbox" className="switch" checked={settings.proactive_enabled}
                  onChange={(e) => run(() => updateSettings({ proactive_enabled: e.target.checked }), '已更新')} />
              </div>
            </>
          )}
        </section>

        <section className="card">
          <h3>記憶</h3>
          <p className="desc">開啟後會參考以前聊過的內容回答，並把新的對話記下來。需要在 .env 設定 OBSIDIAN_VAULT_PATH。</p>
          <div className="row">
            <label htmlFor="memory">長期記憶</label>
            <input id="memory" type="checkbox" className="switch" checked={settings.memory_enabled}
              onChange={(e) => run(() => updateSettings({ memory_enabled: e.target.checked }), '已更新')} />
          </div>
        </section>
      </div>
    </div>
  );
}
