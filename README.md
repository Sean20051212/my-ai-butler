# my-ai-butler

[![Test](https://github.com/Sean20051212/my-ai-butler/actions/workflows/test.yml/badge.svg)](https://github.com/Sean20051212/my-ai-butler/actions/workflows/test.yml)

**一個跑在你自己電腦上、能幫你操作電腦和處理工作的 AI 助理。** 可以選擇加上會說話、有表情的 Live2D 角色。

> 🚧 **開發中**：已有可用的聊天介面，助理會自己查時間、讀網頁、讀寫你授權的資料夾，改動東西前先問你；也能連接 Google 日曆和 Gmail；有分層長期記憶，以及會說話、有表情的角色（Live2D 或圖片，可用語音聊天）。下一步是瀏覽器與操作電腦。各項功能的完成程度見下方[現況](#現況)。

## 為什麼做這個

現在的 AI 聊天程式大多只能「回答」，不能「動手」。這個專案想做的是：

- **幫你把事情做完**：查信、排行程、找檔案、操作應用程式，而不只是告訴你怎麼做。
- **跑在你自己的電腦上**：資料留在本機，可以用本地模型，也能直接操作你的電腦。
- **重要的動作先問你**：寄信、刪檔這類無法復原的動作，執行前一定先經過你確認。
- **有自己的角色**：助理一律以一個角色說話，預設是「個人管家」，你也可以寫自己的角色卡（名字、個性、說話方式、對話範例），放上 Live2D 模型、圖片或 GIF。角色不能改變安全規則。

## 現況

| 功能 | 狀態 |
|---|---|
| 語音對話：自動偵測講完一句、串流回答、可插話打斷 | ✅ 完成 |
| 非回合制對話：補話合併、主動開口、被打斷後接著講 | ✅ 完成（部分功能待實機驗收） |
| Live2D 角色：對嘴、表情、視線追蹤 | ✅ 完成 |
| 螢幕感知：網頁 DOM → 桌面無障礙樹 → 截圖辨識 | ✅ 完成 |
| 本地模型（建議 `qwen3.5:9b`）與雲端模型（OpenAI 相容 API）切換 | ✅ 完成 |
| 聊天介面：對話列表、Markdown、逐字串流、停止生成、對話保存、模型切換 | ✅ 完成 |
| 角色卡：預設「個人管家」，可保存多張、在設定編輯和切換；外觀可上傳 Live2D 模型（zip）或圖片／GIF，聊天畫面右上角顯示並依情緒換表情 | ✅ 完成 |
| 聊天畫面的語音：朗讀回答的口頭摘要（Live2D 對嘴）、🎤 講一句送出、🎧 免持對話、朗讀中插話 | ✅ 完成（需本機語音服務；插話建議戴耳機） |
| 思考循環與工具使用（MCP）：查時間、讀網頁、搜尋、讀寫授權資料夾 | ✅ 完成（搜尋需 Brave API key） |
| 安全機制：改動前確認、私人資料外送前確認、本機通行碼 | ✅ 完成，見 [docs/SECURITY.md](docs/SECURITY.md) |
| 連接 Google 日曆、Gmail：查行程、讀信、建立行程、寫草稿 | ✅ 完成（需自行建立 Google OAuth 用戶端，見 [docs/google-setup.md](docs/google-setup.md)；暫不能直接寄信） |
| 分層記憶：使用者事實、進行中的事、人事物關聯、事件紀錄，每輪回答後自動整理 | ✅ 完成 |
| 瀏覽器與操作電腦 | 📋 規劃中 |
| Windows 安裝檔 | 📋 規劃中 |

完整路線圖見 [CLAUDE.md](CLAUDE.md#路線圖)，更新紀錄見 [CHANGELOG.md](CHANGELOG.md)。

## 架構

```mermaid
flowchart LR
    UI[聊天介面<br/>Electron + React] <-->|HTTP / SSE 串流| API[FastAPI 後端]
    Pet[角色視窗<br/>Live2D，可選] <-->|WebSocket 語音| API
    API --> DB[(對話紀錄<br/>SQLite)]
    API --> LLM[語言模型<br/>Ollama 本地 或 雲端 API]
    API --> Mem[(長期記憶<br/>ChromaDB)]
    API --> Vis[螢幕感知<br/>DOM / 無障礙樹 / VLM]
    API --> STT[語音辨識<br/>faster-whisper]
    API --> TTS[語音合成<br/>CosyVoice2]
```

語言模型、語音合成、語音辨識、螢幕感知都是**可插拔的 provider**：每一種有一個抽象基底類別，再由 factory 依設定選擇實作。要換引擎時只要新增一個實作，不用改上層程式。程式碼在 [`backend/services/`](backend/services/)。

回答是**串流**的：語言模型每生成完一句，那句就馬上送去合成語音，後面的句子在背景平行合成，所以第一句話出來的速度跟整段回答多長無關。

| 部分 | 技術 |
|---|---|
| 桌面程式 | Electron、React 18、Vite、TypeScript |
| 角色視窗 | PixiJS v8、Live2D Cubism 5 |
| 後端 | Python 3.11、FastAPI、SQLite |
| 語言模型 | Ollama（預設 `qwen2.5:7b`），或任何 OpenAI 相容的 API（OpenAI、DeepSeek、OpenRouter…） |
| 語音辨識 | faster-whisper |
| 語音合成 | CosyVoice2（另外微調的聲線，跑在 WSL2） |
| 記憶 | ChromaDB + `nomic-embed-text` |
| 螢幕感知 | Playwright、pywinauto、llava |
| 測試 | pytest + GitHub Actions |

## 快速開始

### 需要準備

- Windows 10/11
- [Python 3.11](https://www.python.org/)
- [Node.js](https://nodejs.org/)（LTS 版）
- [Ollama](https://ollama.com/)

### 安裝

```bat
git clone https://github.com/Sean20051212/my-ai-butler.git
cd my-ai-butler

python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
npm install

ollama pull qwen3.5:9b
ollama pull nomic-embed-text

copy .env.example .env
```

打開 `.env`，依照裡面的註解填好設定。只想先跑起來的話，預設值就可以用。

### 啟動

在已經啟用 venv 的命令列視窗執行：

```bat
start.bat
```

`start.bat` 會依序啟動 Ollama、語音合成服務、後端，再建置聊天介面並開啟桌面程式。

開發介面時可以改用熱更新模式（後端要另外先啟動）：

```bat
python -m uvicorn server:app --host 127.0.0.1 --port 8000 --reload
npm run dev
```

### 可選功能

| 功能 | 怎麼開 |
|---|---|
| 雲端模型 | 左下角 ⚙ 設定 → 外部模型 → 新增；或在 `.env` 設 `LLM_PROVIDER=cloud` |
| 角色 | ⚙ 設定 → 角色：新增、編輯、切換角色卡；外觀上傳圖片或 Live2D 模型 zip；也可以彈出桌面角色視窗 |
| 朗讀回答 | ⚙ 設定 → 角色 → 語音合成（需要本機語音服務，`start.bat` 會一起啟動） |
| 用講的 | 輸入框旁的 🎤（講一句）、🎧（免持對話）；需要 `requirements-optional.txt` 裡的 faster-whisper |
| 讓助理讀寫檔案 | ⚙ 設定 → 連接的應用程式 → 加入資料夾（預設不能碰任何檔案） |
| 網路搜尋 | 申請 [Brave Search API](https://brave.com/search/api/) key，填進 `.env` 的 `BRAVE_API_KEY` |
| 語音輸入、螢幕感知（網頁、桌面） | `pip install -r requirements-optional.txt` |
| 長期記憶 | 預設開啟，存在 `data/memory.db`；⚙ 設定 → 記憶可以查看、修改、暫停。向量搜尋預設用本機 Ollama 的 `nomic-embed-text`，也可以在 `.env` 設 `EMBED_API_*` 改用遠端模型 |

### 目前的限制（之後的「產品化」階段會處理）

- **不含 Live2D 模型**：模型檔不在 repo 裡。主視窗的角色請在 ⚙ 設定 → 角色上傳自己的模型 zip；舊的桌面角色視窗仍讀 `model/` 資料夾。
- **不含語音模型**：語音合成用的是另外微調的 CosyVoice2 聲線，模型權重沒有放進 repo，而且需要 WSL2 和 NVIDIA 顯卡。沒有它也能聊天，只是沒有聲音。
- **部分設定寫死在程式裡**：WSL 路徑、port 等等，換電腦時可能要手動調整。

## 測試

```bat
python -m pytest
npm run typecheck
```

每次 push 時，GitHub Actions 都會自動跑同一套測試。測試不會寫入真正的長期記憶。

## 專案結構

```
ui/               聊天介面（React + Vite + TypeScript）
backend/          FastAPI 後端
  services/       可插拔的 provider：llm / tts / stt / vision / memory
  routes/         HTTP、SSE 與 WebSocket 端點
  storage/        對話紀錄（SQLite）
  chat_turn.py    文字聊天的一輪：存訊息 → 串流回答 → 存回答
tts_service/      跑在 WSL 的語音合成服務
tests/            pytest 測試
docs/             專案現況與開發筆記
main.js           Electron 主程式（聊天視窗 + 可選的角色視窗）
preload.js        聊天介面能呼叫的少數桌面功能
index.html        角色視窗（Live2D、語音）
settings.html     角色視窗的設定（音量、收音、鏡頭）
start.bat         一鍵啟動
```

## 文件

- [docs/STATUS.md](docs/STATUS.md)：專案現況，寫給第一次接觸的工程師
- [docs/SECURITY.md](docs/SECURITY.md)：安全設計與新增功能時的規則
- [docs/plan-phase2-agent.md](docs/plan-phase2-agent.md)：思考循環與 MCP 工具的設計與實測紀錄
- [docs/PROJECT-NOTES.md](docs/PROJECT-NOTES.md)：語音微調、串流管線、對話自然度等開發筆記
- [CHANGELOG.md](CHANGELOG.md)：更新紀錄

## 聲明

開發時使用的角色模型和聲線，素材來自第三方遊戲，**僅供個人開發測試使用，不包含在本 repo 中，也不會出現在正式發行版本**。正式版預設的角色素材會另外準備可合法散布的版本。

## 授權

目前尚未選定授權條款，保留所有權利（All rights reserved）。
