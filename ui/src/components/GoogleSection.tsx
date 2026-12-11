import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, connectGoogle, disconnectGoogle, getGoogle, type GoogleStatus } from '../api';

interface Props {
  /** Google tools came or went: the tool list should be reloaded. */
  onToolsChanged: () => void;
}

const POLL_MS = 1500;
const errText = (err: unknown) => (err instanceof ApiError ? err.message : String(err));

export default function GoogleSection({ onToolsChanged }: Props) {
  const [status, setStatus] = useState<GoogleStatus | null>(null);
  const [error, setError] = useState('');
  const [authUrl, setAuthUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const pollRef = useRef<number | null>(null);

  const stopPolling = () => {
    if (pollRef.current !== null) window.clearInterval(pollRef.current);
    pollRef.current = null;
  };

  const refresh = useCallback(async () => {
    try {
      const st = await getGoogle();
      setStatus(st);
      return st;
    } catch (err) {
      setError(errText(err));
      return null;
    }
  }, []);

  useEffect(() => {
    refresh();
    return stopPolling;
  }, [refresh]);

  const waitForSignIn = () => {
    stopPolling();
    pollRef.current = window.setInterval(async () => {
      const st = await refresh();
      if (!st || !st.login || st.login.pending) return;
      stopPolling();
      setBusy(false);
      setAuthUrl('');
      if (st.login.result !== 'ok') setError(st.login.result ?? '登入失敗');
      onToolsChanged();
    }, POLL_MS);
  };

  const connect = async (service: string) => {
    setError('');
    setBusy(true);
    try {
      const { auth_url } = await connectGoogle([service]);
      setAuthUrl(auth_url);
      // Electron hands http(s) links to the system browser (main.js).
      window.open(auth_url, '_blank');
      waitForSignIn();
    } catch (err) {
      setBusy(false);
      setError(errText(err));
    }
  };

  const disconnect = async () => {
    if (!window.confirm('要中斷 Google 帳號的連接嗎？日曆和 Gmail 都會一起中斷，並撤銷授權。')) return;
    stopPolling();
    setError('');
    setAuthUrl('');
    setBusy(false);
    try {
      setStatus(await disconnectGoogle());
      onToolsChanged();
    } catch (err) {
      setError(errText(err));
    }
  };

  if (!status) {
    return error ? <p className="note">{error}</p> : <p className="note">正在讀取 Google 狀態…</p>;
  }

  const anyConnected = status.services.some((s) => s.connected);

  return (
    <>
      {!status.configured && (
        <p className="desc">
          還沒有設定 Google 的 OAuth 用戶端。照 docs/google-setup.md 建立後，把 GOOGLE_CLIENT_ID、GOOGLE_CLIENT_SECRET
          填進專案的 .env，再重新啟動後端。
        </p>
      )}
      <ul className="provider-list">
        {status.services.map((s) => {
          const broken = s.connected && s.status && s.status !== 'ok';
          return (
            <li key={s.name}>
              <span>
                <span className={`status-dot ${s.connected ? (broken ? 'fail' : 'ok') : 'off'}`} />
                {s.label}
                <small>{s.connected ? (broken ? ` · ${s.status}` : ' · 已連接') : ' · 未連接'}</small>
              </span>
              {!s.connected && status.configured && (
                <button className="btn-secondary" disabled={busy} onClick={() => connect(s.name)}>連接</button>
              )}
            </li>
          );
        })}
      </ul>
      {busy && (
        <p className="desc">
          請在瀏覽器裡登入 Google 並勾選權限（5 分鐘內）。
          {authUrl && <> 瀏覽器沒有自動開啟的話，<a href={authUrl} target="_blank" rel="noreferrer">點這裡</a>。</>}
        </p>
      )}
      {error && <p className="note" style={{ color: 'var(--danger)' }}>{error}</p>}
      {anyConnected && (
        <div className="btn-row">
          <button className="btn-secondary btn-danger" onClick={disconnect}>中斷 Google 連接</button>
        </div>
      )}
      <p className="desc">
        讀信、看行程不用問；建立或修改行程、寫草稿、改標籤、移到垃圾桶都會先問你。
        目前<strong>不能直接寄信或刪除行程</strong>：助理寫好的信會存成草稿，由你自己到 Gmail 寄出。
      </p>
    </>
  );
}
