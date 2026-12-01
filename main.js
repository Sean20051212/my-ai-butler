const { app, BrowserWindow, ipcMain, screen, session } = require('electron');

function createWindow () {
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
  win.loadFile('index.html');

  // 前端 Console 同步寫進 logs/frontend.log（每次啟動覆寫），方便事後查收音/播放問題。
  const fs = require('fs'), path = require('path');
  const logFile = path.join(__dirname, 'logs', 'frontend.log');
  try { fs.mkdirSync(path.dirname(logFile), { recursive: true }); fs.writeFileSync(logFile, ''); } catch (e) {}
  win.webContents.on('console-message', (e, level, message) => {
    const text = (e && typeof e.message === 'string') ? e.message : message;  // Electron 35+ 改用 event 物件
    const t = new Date().toTimeString().slice(0, 8) + '.' + String(Date.now() % 1000).padStart(3, '0');
    try { fs.appendFileSync(logFile, `${t} ${text}\n`); } catch (err) {}
  });

  // 每 16ms：跟著游標移動視窗（拖曳中）＋ 送游標正規化座標給 renderer 做視線追蹤。
  // （renderer 端拿不到 electron.screen，只能由 main process 取全域游標。）
  let dragging = false;
  let locked = false;   // 鎖定：不可拖曳、不可縮放（維持在最上層、固定位置與大小）
  let dragOffset = { x: 0, y: 0 };
  let dragSize = { width: 0, height: 0 };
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
  win.on('closed', () => clearInterval(cursorTimer));

  // 鎖定開關（renderer 送來）
  ipcMain.on('set-locked', (_e, v) => { locked = !!v; });

  // 切換視窗形狀（長方形/正方形）：設成指定尺寸。resizable:false 需暫時解鎖才能縮小。
  ipcMain.on('set-window-shape', (_e, size) => {
    if (win.isDestroyed() || !size) return;
    win.setResizable(true);
    win.setSize(Math.round(size.width), Math.round(size.height));
    win.setResizable(false);
  });

  // 獨立設定視窗（實心、可調大小）。前端設定透過 main 與桌寵視窗同步；
  // 後端設定（大腦/記憶）由設定視窗直接打 /settings API。要加新設定就在
  // settings.html 複製一個區塊即可，架構已預留擴充。
  let settingsWin = null;
  function openSettings() {
    if (settingsWin && !settingsWin.isDestroyed()) { settingsWin.focus(); return; }
    settingsWin = new BrowserWindow({
      width: 380, height: 640, resizable: true, title: '設定',
      backgroundColor: '#1e1e28', alwaysOnTop: true,
      webPreferences: { nodeIntegration: true, contextIsolation: false, webSecurity: false },
    });
    settingsWin.setMenuBarVisibility(false);
    settingsWin.loadFile('settings.html');
    settingsWin.on('closed', () => { settingsWin = null; });
  }
  ipcMain.on('open-settings', openSettings);

  // 設定視窗向桌寵視窗要目前的前端設定快照
  ipcMain.handle('fe-get', () => new Promise((resolve) => {
    if (win.isDestroyed()) return resolve({});
    ipcMain.once('fe-snapshot', (_e, snap) => resolve(snap || {}));
    win.webContents.send('fe-request-snapshot');
    setTimeout(() => resolve({}), 1000);   // 桌寵沒回就給空，避免卡住
  }));
  // 設定視窗改了前端設定 → 轉給桌寵視窗套用
  ipcMain.on('fe-set', (_e, m) => { if (!win.isDestroyed()) win.webContents.send('apply-setting', m); });

  // 手動拖曳（取代 -webkit-app-region: drag，讓滾輪/事件全視窗可用）
  ipcMain.on('drag-start', () => {
    if (locked) return;
    const cur = screen.getCursorScreenPoint();
    const b = win.getBounds();
    dragOffset = { x: cur.x - b.x, y: cur.y - b.y };
    dragSize = { width: b.width, height: b.height };   // 鎖定拖曳期間的尺寸
    dragging = true;
  });
  ipcMain.on('drag-end', () => { dragging = false; });

  // 縮放視窗。resizable:false 的視窗 setSize 無法縮小到比初始還小，故 resize 時暫時解鎖。
  const doResize = (factor) => {
    if (win.isDestroyed()) return;
    const [w, h] = win.getSize();
    win.setResizable(true);
    win.setSize(Math.max(200, Math.round(w * factor)), Math.max(300, Math.round(h * factor)));
    win.setResizable(false);
  };
  ipcMain.on('resize-window', (_e, factor) => doResize(factor));
  // 備用：鍵盤 Ctrl + ↑/↓ 也能縮放（main 端攔截，不受焦點影響）
  win.webContents.on('before-input-event', (event, input) => {
    if (locked || input.type !== 'keyDown' || !input.control) return;
    if (input.code === 'ArrowUp') { doResize(1.05); event.preventDefault(); }
    else if (input.code === 'ArrowDown') { doResize(0.95); event.preventDefault(); }
  });
}

app.commandLine.appendSwitch('log-level', '3');

app.whenReady().then(() => {
  // Grant microphone (voice input) to the renderer; deny anything else we
  // don't use. Without this, getUserMedia() in the renderer is rejected.
  session.defaultSession.setPermissionRequestHandler((_wc, permission, callback) => {
    callback(permission === 'media');
  });
  createWindow();
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});