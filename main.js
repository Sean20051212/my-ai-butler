const { app, BrowserWindow, dialog, ipcMain, screen, session, shell } = require('electron');
const fs = require('fs');
const path = require('path');

// ── Main window: the chat app (ui/, React) ───────────────────────────────────
// `npm run dev` passes --dev-url=http://localhost:5173 (Vite dev server, hot
// reload). Otherwise the built app in ui/dist is loaded (`npm run build:ui`).
const devUrlArg = process.argv.find((a) => a.startsWith('--dev-url='));
const DEV_URL = devUrlArg ? devUrlArg.slice('--dev-url='.length) : null;
const UI_DIST = path.join(__dirname, 'ui', 'dist', 'index.html');

let mainWin = null;
let petWin = null;

// ── Backend access token (see backend/auth.py) ──────────────────────────────
// The backend writes it to data/auth_token on first start; web pages can't read
// local files, so only this app's windows can talk to the backend. Read fresh on
// every request so a backend that started after the app (or regenerated the
// token) is picked up.
const TOKEN_FILE = process.env.AUTH_TOKEN_PATH || path.join(__dirname, 'data', 'auth_token');
ipcMain.handle('auth:token', () => {
  try { return fs.readFileSync(TOKEN_FILE, 'utf8').trim(); } catch (e) { return ''; }
});

// ── Navigation lock-down for every window ───────────────────────────────────
// Our windows only ever show local pages. If anything tried to navigate one to
// a web page (a stray link, injected markup), refuse — the character and
// settings windows have Node.js access, so remote content there would be able
// to run programs on this computer. http(s) links open in the system browser.
const isAppUrl = (url) => url.startsWith('file://') || (DEV_URL && url.startsWith(DEV_URL));
app.on('web-contents-created', (_e, contents) => {
  contents.on('will-navigate', (event, url) => {
    if (!isAppUrl(url)) {
      event.preventDefault();
      if (/^https?:\/\//.test(url)) shell.openExternal(url);
    }
  });
  contents.on('will-attach-webview', (event) => event.preventDefault());
  contents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
});

function createMainWindow() {
  mainWin = new BrowserWindow({
    width: 1100,
    height: 760,
    minWidth: 640,
    minHeight: 480,
    title: 'my-ai-butler',
    backgroundColor: '#1b1b1f',
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  mainWin.setMenuBarVisibility(false);
  mainWin.once('ready-to-show', () => mainWin.show());
  mainWin.on('closed', () => { mainWin = null; });

  if (DEV_URL) {
    // Vite may still be starting when Electron launches: retry until it answers.
    const load = () => mainWin && mainWin.loadURL(DEV_URL).catch(() => setTimeout(load, 500));
    load();
  } else if (fs.existsSync(UI_DIST)) {
    mainWin.loadFile(UI_DIST);
  } else {
    mainWin.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(
      '<body style="font-family:sans-serif;background:#1b1b1f;color:#eee;padding:24px">' +
      '<h2>找不到介面檔案</h2><p>請先執行 <code>npm run build:ui</code>，或用 <code>npm run dev</code> 開發模式啟動。</p></body>'));
  }
}

// IPC exposed to the chat app through preload.js (window.butler).
ipcMain.handle('dialog:pick-folder', async () => {
  const result = await dialog.showOpenDialog(mainWin || undefined, {
    title: '選擇要授權給助理的資料夾',
    properties: ['openDirectory'],
  });
  return result.canceled || !result.filePaths.length ? null : result.filePaths[0];
});
ipcMain.handle('pet:open', () => { openPetWindow(); return true; });
ipcMain.handle('pet:close', () => { if (petWin && !petWin.isDestroyed()) petWin.close(); return false; });
ipcMain.handle('pet:is-open', () => !!(petWin && !petWin.isDestroyed()));

function notifyPetState() {
  if (mainWin && !mainWin.isDestroyed()) mainWin.webContents.send('pet:state', !!(petWin && !petWin.isDestroyed()));
}

// ── Character window: the Live2D pet (index.html) ────────────────────────────
// Optional, opened from the chat app when roleplay is on. Unchanged legacy
// window (voice, Live2D), so it keeps its old nodeIntegration setup for now.
let dragging = false;
let locked = false;   // 鎖定：不可拖曳、不可縮放（維持在最上層、固定位置與大小）
let dragOffset = { x: 0, y: 0 };
let dragSize = { width: 0, height: 0 };

function openPetWindow() {
  if (petWin && !petWin.isDestroyed()) { petWin.focus(); return; }
  const win = new BrowserWindow({
    width: 500,
    height: 800,
    transparent: true,
    frame: false,
    alwaysOnTop: true,
    hasShadow: false,
    resizable: false,       // frameless 視窗若可調大小，上緣會變 resize 把手、擋住往上拖曳
    maximizable: false,
    fullscreenable: false,
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
      webSecurity: false
    }
  });
  petWin = win;
  win.loadFile('index.html');

  // 前端 Console 同步寫進 logs/frontend.log（每次開啟覆寫），方便事後查收音/播放問題。
  const logFile = path.join(__dirname, 'logs', 'frontend.log');
  try { fs.mkdirSync(path.dirname(logFile), { recursive: true }); fs.writeFileSync(logFile, ''); } catch (e) {}
  win.webContents.on('console-message', (e, level, message) => {
    const text = (e && typeof e.message === 'string') ? e.message : message;  // Electron 35+ 改用 event 物件
    const t = new Date().toTimeString().slice(0, 8) + '.' + String(Date.now() % 1000).padStart(3, '0');
    try { fs.appendFileSync(logFile, `${t} ${text}\n`); } catch (err) {}
  });

  // 每 16ms：跟著游標移動視窗（拖曳中）＋ 送游標正規化座標給 renderer 做視線追蹤。
  // （renderer 端拿不到 electron.screen，只能由 main process 取全域游標。）
  const cursorTimer = setInterval(() => {
    if (win.isDestroyed()) return;
    const cur = screen.getCursorScreenPoint();
    if (dragging) {
      // 用 setBounds 並鎖定固定寬高，避免透明視窗在縮放環境下每次移動就長大 1px
      win.setBounds({ x: cur.x - dragOffset.x, y: cur.y - dragOffset.y, width: dragSize.width, height: dragSize.height });
    }
    const b = win.getContentBounds();
    const nx = (cur.x - b.x) / b.width * 2 - 1;
    const ny = -((cur.y - b.y) / b.height * 2 - 1);   // focusController 的 Y 是上正，需反轉螢幕座標
    win.webContents.send('cursor', { nx, ny });
  }, 16);
  win.on('closed', () => {
    clearInterval(cursorTimer);
    dragging = false;
    petWin = null;
    if (settingsWin && !settingsWin.isDestroyed()) settingsWin.close();
    notifyPetState();
  });

  // 備用：鍵盤 Ctrl + ↑/↓ 也能縮放（main 端攔截，不受焦點影響）
  win.webContents.on('before-input-event', (event, input) => {
    if (locked || input.type !== 'keyDown' || !input.control) return;
    if (input.code === 'ArrowUp') { doResize(1.05); event.preventDefault(); }
    else if (input.code === 'ArrowDown') { doResize(0.95); event.preventDefault(); }
  });
  notifyPetState();
}

const petAlive = () => petWin && !petWin.isDestroyed();

// 縮放視窗。resizable:false 的視窗 setSize 無法縮小到比初始還小，故 resize 時暫時解鎖。
function doResize(factor) {
  if (!petAlive()) return;
  const [w, h] = petWin.getSize();
  petWin.setResizable(true);
  petWin.setSize(Math.max(200, Math.round(w * factor)), Math.max(300, Math.round(h * factor)));
  petWin.setResizable(false);
}

// 鎖定開關（renderer 送來）
ipcMain.on('set-locked', (_e, v) => { locked = !!v; });

// 切換視窗形狀（長方形/正方形）：設成指定尺寸。resizable:false 需暫時解鎖才能縮小。
ipcMain.on('set-window-shape', (_e, size) => {
  if (!petAlive() || !size) return;
  petWin.setResizable(true);
  petWin.setSize(Math.round(size.width), Math.round(size.height));
  petWin.setResizable(false);
});

// 角色視窗專用的設定視窗（音量、收音、鏡頭…）。前端設定透過 main 與角色視窗同步；
// 後端設定（大腦/記憶）由設定視窗直接打 /settings API。
let settingsWin = null;
function openSettings() {
  if (settingsWin && !settingsWin.isDestroyed()) { settingsWin.focus(); return; }
  settingsWin = new BrowserWindow({
    width: 380, height: 640, resizable: true, title: '角色設定',
    backgroundColor: '#1e1e28', alwaysOnTop: true,
    webPreferences: { nodeIntegration: true, contextIsolation: false, webSecurity: false },
  });
  settingsWin.setMenuBarVisibility(false);
  settingsWin.loadFile('settings.html');
  settingsWin.on('closed', () => { settingsWin = null; });
}
ipcMain.on('open-settings', openSettings);

// 設定視窗向角色視窗要目前的前端設定快照
ipcMain.handle('fe-get', () => new Promise((resolve) => {
  if (!petAlive()) return resolve({});
  ipcMain.once('fe-snapshot', (_e, snap) => resolve(snap || {}));
  petWin.webContents.send('fe-request-snapshot');
  setTimeout(() => resolve({}), 1000);   // 角色視窗沒回就給空，避免卡住
}));
// 設定視窗改了前端設定 → 轉給角色視窗套用
ipcMain.on('fe-set', (_e, m) => { if (petAlive()) petWin.webContents.send('apply-setting', m); });

// 手動拖曳（取代 -webkit-app-region: drag，讓滾輪/事件全視窗可用）
ipcMain.on('drag-start', () => {
  if (locked || !petAlive()) return;
  const cur = screen.getCursorScreenPoint();
  const b = petWin.getBounds();
  dragOffset = { x: cur.x - b.x, y: cur.y - b.y };
  dragSize = { width: b.width, height: b.height };   // 鎖定拖曳期間的尺寸
  dragging = true;
});
ipcMain.on('drag-end', () => { dragging = false; });
ipcMain.on('resize-window', (_e, factor) => doResize(factor));

app.commandLine.appendSwitch('log-level', '3');

app.whenReady().then(() => {
  // Grant microphone (voice input) to the renderer; deny anything else we
  // don't use. Without this, getUserMedia() in the renderer is rejected.
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
    callback(permission === 'media');
  });
  createMainWindow();
  // --pet: open the character window at launch too (old start-up behaviour).
  if (process.argv.includes('--pet')) openPetWindow();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
