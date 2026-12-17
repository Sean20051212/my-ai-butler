import { useEffect, useState } from 'react';
import GoogleSection from './GoogleSection';
import MemorySection from './MemorySection';
import {
  ApiError,
  activatePersona,
  addCloudProvider,
  deleteCloudProvider,
  getTools,
  listPersonas,
  updateSettings,
  type Persona,
  type Settings,
  type ToolsStatus,
} from '../api';

const SERVER_NAMES: Record<string, string> = {
  files: '檔案', web: '網頁與搜尋', clock: '時間', calendar: 'Google 日曆', gmail: 'Gmail', memory: '記憶',
};

interface Props {
  settings: Settings | null;
  onChange: (s: Settings) => void;
  petOpen: boolean;
  /** Scroll to this section when the page opens. */
  focus?: 'memory' | null;
}

const errText = (err: unknown) => (err instanceof ApiError ? err.message : String(err));
const inElectron = typeof window !== 'undefined' && !!window.butler;

export default function SettingsPage({ settings, onChange, petOpen, focus }: Props) {
  const [note, setNote] = useState<{ text: string; ok: boolean } | null>(null);
  const [localModel, setLocalModel] = useState(settings?.chat_model ?? '');
  const [form, setForm] = useState({ name: '', base_url: '', model: '', api_key: '' });
  const [showForm, setShowForm] = useState(false);
  const [tools, setTools] = useState<ToolsStatus | null>(null);
  const [folderInput, setFolderInput] = useState('');
  const [personas, setPersonas] = useState<{ personas: Persona[]; active_id: string } | null>(null);

  useEffect(() => { setLocalModel(settings?.chat_model ?? ''); }, [settings?.chat_model]);
  const loadTools = () => { getTools().then(setTools).catch(() => setTools(null)); };
  useEffect(loadTools, []);
  useEffect(() => { listPersonas().then(setPersonas).catch(() => setPersonas(null)); }, []);
  const loaded = !!settings;
  useEffect(() => {
    if (focus === 'memory' && loaded) document.getElementById('memory-section')?.scrollIntoView({ block: 'start' });
  }, [focus, loaded]);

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

  const switchPersona = async (id: string) => {
    try {
      const card = await activatePersona(id);
      setPersonas((p) => (p ? { ...p, active_id: card.id } : p));
      onChange({ ...settings, active_persona: card.id });
      setNote({ text: `已切換成「${card.name}」，下一句開始生效`, ok: true });
    } catch (err) {
      setNote({ text: errText(err), ok: false });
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

  const folders = settings.allowed_folders ?? [];
  const saveFolders = (next: string[], okText: string) =>
    run(() => updateSettings({ allowed_folders: next }), okText);
  const addFolder = async () => {
    let path = folderInput.trim();
    if (inElectron) {
      const picked = await window.butler!.pickFolder().catch(() => null);
      if (!picked) return;
      path = picked;
    }
    if (!path) return;
    await saveFolders([...folders, path], `已授權：${path}`);
    setFolderInput('');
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
          <h3>連接的應用程式</h3>
          <p className="desc">助理可以使用的工具。會改變內容的動作（例如寫入檔案）一定會先問你；讀過你的檔案之後要連網，也會先問你。</p>

          <h3 style={{ marginTop: 12 }}>檔案存取</h3>
          <p className="desc">助理只能讀寫你授權的資料夾（含子資料夾）。不授權就完全不能碰你的檔案。</p>
          <ul className="folder-list">
            {folders.length === 0 && <li><span className="note">還沒有授權任何資料夾。</span></li>}
            {folders.map((f) => (
              <li key={f}>
                <code>{f}</code>
                <button className="btn-secondary btn-danger"
                  onClick={() => saveFolders(folders.filter((x) => x !== f), `已移除：${f}`)}>移除</button>
              </li>
            ))}
          </ul>
          <div className="btn-row">
            {!inElectron && (
              <input type="text" placeholder="資料夾完整路徑" value={folderInput}
                onChange={(e) => setFolderInput(e.target.value)} style={{ flex: 1 }} />
            )}
            <button className="btn-secondary" onClick={addFolder}>＋ 加入資料夾</button>
          </div>

          <h3 style={{ marginTop: 12 }}>網路搜尋</h3>
          <div className="row">
            <span>
              <span className={`status-dot ${settings.web_search_configured ? 'ok' : 'off'}`} />
              Brave Search {settings.web_search_configured ? '已設定' : '未設定'}
            </span>
          </div>
          {!settings.web_search_configured && (
            <p className="desc">到 Brave Search API 申請 key，填進專案的 .env（BRAVE_API_KEY=…）後重新啟動後端。沒有設定時，助理仍可讀取你給的網址。</p>
          )}

          <h3 style={{ marginTop: 12 }}>Google 日曆與 Gmail</h3>
          <GoogleSection onToolsChanged={loadTools} />

          <h3 style={{ marginTop: 12 }}>工具服務</h3>
          {tools ? (
            <ul className="provider-list">
              {Object.entries(tools.servers).map(([name, status]) => {
                const count = tools.tools.filter((t) => t.server === name).length;
                return (
                  <li key={name}>
                    <span>
                      <span className={`status-dot ${status === 'ok' ? 'ok' : 'fail'}`} />
                      {SERVER_NAMES[name] ?? name}
                      <small>{status === 'ok' ? ` · ${count} 個工具` : ` · ${status}`}</small>
                    </span>
                  </li>
                );
              })}
            </ul>
          ) : <p className="note">讀取不到工具狀態。</p>}
          <p className="desc">要加入其他 MCP 服務（例如 GitHub、Notion），編輯 data/mcp_servers.json（格式與 Claude Desktop 相同），再重新啟動後端。</p>
        </section>

        <section className="card">
          <h3>角色</h3>
          <p className="desc">助理一律用目前的角色說話。角色只決定名字、個性和說話方式，安全規則和確認機制不受角色影響。編輯角色卡的功能下一步加入。</p>
          <div className="row">
            <label htmlFor="persona">目前的角色</label>
            {personas ? (
              <select id="persona" value={personas.active_id} onChange={(e) => switchPersona(e.target.value)}>
                {personas.personas.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}{p.builtin ? '（預設）' : ''}</option>
                ))}
              </select>
            ) : <span className="note">讀取不到角色卡</span>}
          </div>
          <div className="row">
            <span>角色視窗（Live2D、語音）</span>
            {inElectron ? (
              <button className="btn-secondary" onClick={() => (petOpen ? window.butler!.closePet() : window.butler!.openPet())}>
                {petOpen ? '關閉角色視窗' : '開啟角色視窗'}
              </button>
            ) : <span className="note">只能在桌面程式裡開啟</span>}
          </div>
          <div className="row">
            <label htmlFor="proactive">角色視窗裡會主動找你聊天</label>
            <input id="proactive" type="checkbox" className="switch" checked={settings.proactive_enabled}
              onChange={(e) => run(() => updateSettings({ proactive_enabled: e.target.checked }), '已更新')} />
          </div>
        </section>

        <MemorySection settings={settings} onSettings={onChange} />
      </div>
    </div>
  );
}
