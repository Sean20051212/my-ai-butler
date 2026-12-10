import { useEffect, useState } from 'react';
import { ApiError, getSettings } from './api';

// App shell: sidebar + main area. The chat view and settings page plug in here.
export default function App() {
  const [status, setStatus] = useState<'checking' | 'ok' | 'offline'>('checking');
  const [error, setError] = useState('');

  useEffect(() => {
    getSettings()
      .then(() => setStatus('ok'))
      .catch((err) => {
        setStatus('offline');
        setError(err instanceof ApiError ? err.message : String(err));
      });
  }, []);

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="sidebar-head">
          <button className="btn-primary" disabled>＋ 新對話</button>
        </div>
        <div className="conv-list" />
      </aside>
      <main className="main">
        <div className="topbar"><div className="topbar-title">my-ai-butler</div></div>
        {status === 'offline' && <div className="banner"><span>{error}</span></div>}
        <div className="welcome">
          <h1>my-ai-butler</h1>
          <p>{status === 'checking' ? '正在連線後端…' : status === 'ok' ? '後端已連線' : '後端未連線'}</p>
        </div>
      </main>
    </div>
  );
}
