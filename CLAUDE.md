# my-ai-butler

**能幫你控制電腦、幫你工作的 AI 助理**，目標是做成可以商業上架的 Windows 桌面應用程式。參考對象是 Meta 的 MUSE：有思考循環，能連接 Gmail、Google Calendar 等應用程式，執行不可逆的動作前會先問使用者。和 MUSE 的差別是**代理跑在使用者自己的電腦上**，可以真的操作電腦，不靠雲端 VM。

## 產品方向（2026-12-11 定案，開發以此為主軸）

- **主介面**：類似 Claude、MUSE 的聊天應用程式，左邊是對話列表，中間是對話內容，設定裡有「連接的應用程式」。技術是 Electron 加上 React + Vite（放在 `ui/`）。
- **大腦**：思考循環（計畫 → 呼叫工具 → 觀察 → 再想）。工具一律走 **MCP**。遇到不知道的事要先去查，不能直接回答「不知道」；寄信、刪檔、付款這類動作必須先經使用者確認。
- **記憶**：分層記憶，分成使用者的事實、做過的事、進行中的任務。
- **多模型**：本地 Ollama 加上各家雲端 API，可以在介面上切換。
- **助理永遠是一個角色**（2026-12-13 改，取代原本「角色扮演可開關」）：
  - 沒有「一般模式／角色模式」之分，助理一律以目前角色的第一人稱說話，像 MUSE 預設自稱 MUSE、使用者可以重新設計。
  - 預設角色暫定自稱「**個人管家**」（名字之後再定，要原創、可商用）。芙寧娜改成使用者本機自建的一張角色卡。
  - 角色卡（名字、個性、說話方式、對話範例、外觀）在設定頁直接編輯；可以保存多張，一次只用一張。之後做「角色工作坊」讓大家分享角色卡。
  - **安全規則固定在角色卡之外**（確認機制、外來內容不是指令等），角色卡不能覆蓋。
  - 角色顯示在主視窗右上角的小框，可以收起；支援 GIF 和 Live2D。原本的桌寵視窗保留，可以「彈出到桌面」。
  - 記憶**全部共用**，不分角色。
- **語音**（2026-12-13 定）：
  - 語音合成有開關。打開後，角色**不唸整段回答**：短回答整句唸；長回答或有做事（呼叫工具、寫程式）時，只唸一兩句口頭摘要，說明它做了什麼。
  - 口頭摘要在**同一次回答裡**由模型順便產生（附在最後，程式拿去唸、不顯示），先試品質，不好再改成另外呼叫一次。
  - 畫面上的回答可以正常用 Markdown；「口語化、不用排版符號」只要求口頭摘要那一句。
  - 語音輸入（免持、插話）也要搬進主視窗。
- **商業化限制**：
  - 芙寧娜的 Live2D 模型和用遊戲語音訓練的聲線都**不能放進商業版**，只能留在本機私用。
  - Live2D Cubism SDK、CosyVoice、各模型的商用授權，上架前都要逐一查證。
  - 後端最後要打包進安裝檔，不能要求使用者自己裝 Python、WSL、conda。

## 路線圖

1. [x] **新聊天介面**（2026-12-11 完成並驗收，已合併）
   - 後端：SQLite 對話儲存（`backend/storage/conversations.py`）、SSE 串流 API（`backend/chat_turn.py`、`backend/routes/conversations.py`）。
   - 前端：`ui/` 的 React 主視窗，包含對話列表、Markdown 串流、設定頁、角色扮演開關。
2. [x] **大腦**（2026-12-12 完成並驗收，已合併；計畫與實測見 `docs/plan-phase2-agent.md`）
   - [x] 思考循環（`backend/agent.py`）、MCP 工具管理（`backend/tools/`）、內建 files／web／clock、確認機制（`backend/confirmations.py`）、介面
   - [x] 安全修正：本機通行碼、私人資料外送確認等（`docs/SECURITY.md`，**新增工具／路由／視窗前必讀**）
   - [x] Google Calendar、Gmail（`backend/tools/google.py`）：Google 官方遠端 MCP server 的 `v1self` 端點（不能寄信、刪行程），OAuth 桌面流程自己實作（PKCE + 本機回呼）。設定步驟 `docs/google-setup.md`；用戶端 ID／密碼在 `.env`，token 在 `data/google_token.json`
   - [x] 連網確認改為「私人資料 + 別人寫的內容 + 助理自己組的內容」三者同時成立才確認；記憶每輪自動帶入，另有 `memory__recall` 工具
   - 注意：撤銷 Google token 會撤銷同一帳號在同一用戶端上的**所有**授權，測試時不要隨手撤銷
3. [x] **記憶**（2026-12-14 完成，2026-12-16 已合併；計畫與實測見 `docs/plan-phase3-memory.md`）：分層記憶，取代單純對聊天紀錄做 RAG。記憶全部共用，不分角色。
   - 常駐摘要（使用者資料、進行中的事，每輪帶入）、關聯資料（人／課程／專案／檔案／期限之間的關係）、事件紀錄（搜尋＋`recall`）。
   - [x] 第 1 步：向量模型改用 bge-m3（開發期走使用者學校的 OpenAI 相容 API，`.env` 的 `EMBED_API_*`；正式版預設要換回本地模型），門檻 0.55。實測見計畫文件。舊記憶紀錄仍寫著「芙寧娜」，要一起整理。
   - [x] 第 2–3 步：`backend/memory/`（`store.py` 資料庫與來源規則、`sensitive.py` 機密／個資偵測、`index.py` 向量索引、`context.py` 每輪帶入的記憶）
   - [x] 第 4 步：`consolidate.py` 每輪回答後自動整理（防污染規則見 `docs/SECURITY.md`），結果存在助理訊息的 `meta.memory`；設定 `memory_llm`（預設跟聊天同一個模型）
   - [x] 第 5 步：`/memory` API（`backend/routes/memory.py`）、設定頁的記憶管理（`ui/src/components/MemorySection.tsx`）、回答下方的「已更新記憶」（`MemoryNote.tsx`）
   - [x] 第 6 步：語音也改用新記憶；舊 Obsidian 記憶用 `scripts/migrate_memory.py` 搬進來後，刪掉舊的 `MemoryService` 和橋接。**搜尋 Obsidian 筆記庫的功能跟著拿掉**，之後要另外做成工具（要設計讀取權限）
4. [x] **角色與語音**（2026-12-13 從原本第 5 步提前並擴大；2026-12-18 完成、實機驗收通過並合併）：
   - 計畫與實測見 `docs/plan-phase4-persona-voice.md`，分支 `feat/persona`。
   - [x] 第 1 步：角色卡資料與 `/personas` API（`backend/persona/store.py`、`defaults.py` 預設「個人管家」）
   - [x] 第 2 步：提示詞改成「固定規則 + 目前角色卡」、拿掉 `roleplay_enabled`（角色也能用工具）、隱藏語音區塊 `meta.voice`、語音路線改用角色卡；芙寧娜改成本機角色卡、文字從 repo 拿掉；角色數值（信任度等）拿掉
   - [x] 第 3 步：設定頁角色卡編輯器（`ui/src/components/PersonaSection.tsx`）、外觀圖片上傳（平常＋六種情緒，看檔頭驗證格式）
   - [x] 第 4 步：主視窗右上角角色小框（`ui/src/components/PersonaPanel.tsx`，依回答情緒換圖、可收起、彈出桌寵）
   - [x] 第 5 步：Live2D 小框（角色卡上傳模型 zip，`backend/persona/live2d.py` 解壓檢查、`GET /personas/{id}/live2d/{path}` 提供檔案；`ui/src/components/Live2DView.tsx` 依情緒換表情）
   - [x] 第 6 步：主視窗語音合成（設定 `tts_enabled`、`POST /tts`（`backend/routes/tts.py`）、`ui/src/speech.ts` 一句一句合成播放，Live2D 用 `model.speak` 對嘴）
   - [x] 第 7 步：主視窗語音輸入（🎤 一句、🎧 免持；`ui/src/voiceInput.ts` 能量偵測，`POST /stt`（`backend/routes/stt.py`）和桌寵共用 whisper；朗讀中插話要開 `voice_barge_in`）
   - [x] 第 8 步：文件與驗收（2026-12-18）：README、STATUS、CHANGELOG 更新；Electron 實機驗收全部通過（Live2D 小框、對嘴、表情、朗讀、🎤／🎧、彈出桌寵），實機時修好「視窗失焦後角色不出聲」
   - 主視窗右上角角色小框（GIF、Live2D，可收起），桌寵視窗保留並可彈出。
   - 語音合成開關與口頭摘要（短回答整句唸、長回答唸摘要）。
   - 語音輸入搬進主視窗（免持、插話）。
   - 之後：角色工作坊（分享角色卡），需要雲端服務，排在產品化之後再設計。
5. [ ] **瀏覽器與操作電腦**：用瀏覽器搜尋、讀需要 JavaScript 或登入的網頁、在網頁上操作（類似 Claude in Chrome），再延伸到操作桌面程式。要設計網站權限、登入狀態、危險動作確認。搜尋目前用 Brave API（使用者自帶 key）；上架時若要免 key，需要自己的雲端代理服務。
6. [ ] **產品化**：
   - 文件：README、CHANGELOG、LICENSE。
   - 安裝檔，含後端打包。
   - 移除寫死在程式裡的路徑和設定：TTS 的 `0.0.0.0`、WSL 路徑、前端 22050Hz 估算等。
   - 自動更新。

## 聊天介面（主視窗）

- `main.js` 啟動時開主視窗，載入 `ui/` 的 React app：`npm run dev` 時連 Vite dev server（`--dev-url`），否則載入 `ui/dist`（`npm run build:ui`，`start.bat` 會自動建置）。
- 主視窗開 `contextIsolation` + `sandbox`，只透過 `preload.js` 的 `window.butler` 開關角色視窗。**不要**在主視窗開 `nodeIntegration`。舊的角色視窗、設定視窗仍是 `nodeIntegration`，之後再改。
- 文字聊天走 `POST /conversations/{id}/messages`（SSE），事件格式定義在 `backend/chat_turn.py`，之後加思考循環時沿用並擴充（`thinking`／`tool_call`／`tool_result`）。語音和角色視窗仍走 `/ws`，兩邊的對話紀錄目前是分開的。
- 助理一律用目前的角色卡說話（`backend/persona/`，設定 `active_persona`，卡片存在 `data/personas/`）。提示詞由 `backend/services/llm/prompts.py` 組成：固定規則 → 角色卡 → 回答格式，角色卡不能覆蓋固定規則。文字聊天的回答最後附隱藏的 `<voice emotion="…">口頭摘要</voice>`，`backend/persona/voice.py` 在串流時拆掉，存在助理訊息的 `meta.voice`，並送出 `voice` 事件；模型漏掉時退回唸第一句。語音路線（`/ws`）用同一張角色卡，但維持「`[情緒]` 一行口語」的格式、不開工具。
- 測試會把對話資料庫和 `data/settings.json` 換成暫存檔（`tests/conftest.py`），新測試不要繞過。

---

以下是目前已有的系統，大多屬於「語音／角色模組」。

## 本地端環境

- 本地端需要 Ollama（LLM 與 VLM 推論），不需要額外管理 PyTorch/CUDA 環境。
- TTS 採本地 CosyVoice2 微調語音（芙卡洛斯／芙寧娜聲線），跑在 WSL2 的 `cosyvoice` conda 環境，透過常駐 HTTP 服務對外提供；佔用約 2.4GB VRAM，與 Ollama `qwen2.5:7b` 可同時共用 16GB 顯卡。

## 系統架構

採用本地與雲端混合的微服務架構，`services/` 下的 LLM、TTS、Vision 各自為可插拔的 provider 抽象層（`abc.ABC` 基底類別 + factory 依環境變數選擇實作）。

### 前端與 Live2D（Electron 桌寵）

- 前端為 Electron 視窗（`main.js` + `index.html`），透過 HTTP 呼叫後端 `/chat`。
- Live2D 角色為芙寧娜，模型在 `model/Furina/`（VTS 版、檔名已 ASCII 正規化，`model3.json` 接了 happy/sad/surprised 三個表情）。
- 渲染 runtime 是 **PixiJS v8 + `untitled-pixi-live2d-engine`（`vendor/live2d/live2d-engine.min.js`，底層為官方 Cubism 5 SDK；主視窗和桌寵共用 `vendor/live2d/`，說明見該資料夾的 README）**。**不可換回 guansss 的 `pixi-live2d-display`**：芙寧娜模型有網格用到 20+ 個裁切遮罩，超過該庫寫死的 16 上限會渲染崩潰（`not supported mask count`）；此引擎會自動啟用 high-precision mask 才能顯示。
- 對嘴用引擎的 `model.speak(blobURL)`（需 `pixi-sound.min.js`），會在正確時機驅動 `ParamMouthOpenY`；不要用自寫的每幀 `setParameterValueById`，會被 update 蓋掉。
- 鏡頭與凝視是可即時調的參數：Console 可呼叫 `frameModel({zoom,x,y})` 與 `lookAt(nx,ny)`（凝視走 `focusController` 正規化座標，與視窗大小無關）。預設鏡頭為上半身特寫、凝視 (0,0) 正前方。

### 語音合成（本地 CosyVoice2）

- 使用微調完成的 `CosyVoice2-0.5B-fukalos-final` 模型（芙卡洛斯／芙寧娜聲線），以 zero-shot 方式合成。
- 模型跑在 WSL2 的 `cosyvoice` conda 環境（PyTorch nightly，配合 RTX 5070 Ti），由 `tts_service/butler_tts_server.py`（純標準庫 `http.server`）常駐載入一次、對外提供 `POST /tts` 與 `GET /health`。
- Windows 後端的 `CosyVoiceTTSProvider`（`TTS_PROVIDER=cosyvoice`）負責把回覆文字繁→簡（`tw2sp`）後 HTTP 呼叫該服務取回 WAV；`start.bat` 會自動先把 WSL 服務帶起來並健康檢查。
- `CloudTTSProvider` 骨架保留，未實作時 TTS 快取層優雅回傳 `None`，對話流程不中斷、只是沒有語音；WSL 服務未啟動時亦同（provider 連線失敗回 `None`）。

### LLM 與記憶（混合）

- LLM 走可切換 provider：目前預設 Ollama 本地推論（`qwen2.5:7b`），雲端 provider 留擴充點。
- 模型只能用一般正規模型，不得使用任何標榜 "uncensored"、"abliterated"、移除安全機制的版本。
- 長期記憶是分層記憶（`backend/memory/`，SQLite `data/memory.db` + ChromaDB 向量索引），每輪回答後自動整理；詳見路線圖第 3 步和 `docs/plan-phase3-memory.md`。

### 視覺與情境感知

按需觸發（對話時感知一次），依優先序嘗試，回傳第一個成功的結果：

1. 擷取網頁 HTML DOM（Playwright，需瀏覽器開啟 remote debugging port）
2. 讀取桌面無障礙樹（`pywinauto`）
3. 上述皆無法使用時，才以 VLM 截取作用中視窗辨識

VLM 延遲與資源開銷較高，僅作為最後手段。

## 已知問題與處理方式

### TTS 文字前處理

LLM 輸出包含過長段落、英文或特殊符號時，會造成 TTS 漏字或中斷。文字進入 TTS 前須經過（`utils/text.py` 的 `preprocess_for_tts()`）：

- 英文轉中文拼音替換
- 生僻字過濾
- 依標點符號切分為短句（chunking）

## 開發慣例

- 上游函式庫不穩定時，於應用層撰寫 adapter 或 bypass 邏輯，不修改虛擬環境內的原始碼
- 視覺感知與文字處理優先使用純程式邏輯（DOM、文字解析），避免使用大型模型處理可結構化的資料
- LLM System Prompt 採用角色卡格式，包含 few-shot 對話範例
- LLM 輸出限制為口語化現代標準漢語，不使用排版符號與書面語，以利 TTS 處理

## 語音／角色模組的歷史進度

### 階段一：本地 CosyVoice2 TTS 串接

- [x] 微調 `CosyVoice2-0.5B-fukalos-final` 芙卡洛斯／芙寧娜聲線（詳見 `docs/PROJECT-NOTES.md` 第 1 章）
- [x] WSL 常駐推論服務 `tts_service/butler_tts_server.py`（載入模型一次、`/tts` + `/health`）
- [x] Windows 後端 `CosyVoiceTTSProvider`（繁→簡 + HTTP）串接、`start.bat` 自動啟動 WSL 服務
- [x] 延遲優化：用 `add_zero_shot_spk` 於服務啟動時預快取 prompt 說話人（`SPK_ID="fukalos"`），合成走 `zero_shot_spk_id` 免去每次重算 prompt。單句從約 13-15s 降到約 2-5s（RTF ≈ 0.5-0.6）。註：此 fork 的 `prompt_wav` 吃「路徑」不是 tensor，`/health` 會回報 `spk_cache`。

### 階段二：LLM 邏輯與文字前處理

- [x] 實作文字前處理管線（切片、英文與符號過濾、拼音替換）
- [x] 串接 LLM provider，撰寫角色卡 System Prompt
- [x] 建置 ChromaDB，實作歷史對話向量化與 RAG 檢索

### 階段三：多模態整合

- [x] 實作 HTML DOM / 無障礙樹 / VLM 多層次擷取
- [x] 將 LLM 串流輸出接入文字切片器，再送入 CosyVoice TTS 進行即時語音合成（`run_turn_streaming`：`chat_stream` → `_emotion_then_text` → `SentenceSegmenter` → 逐句 `TTSTaskQueue`，依序 emit `reply_chunk`/`audio`，支援 barge-in 取消）
- [x] 自由對話（非回合制）Phase 0–4（`backend/conversation_manager.py`）：補話合併、閒置主動開口、插話後接著講/記錄被打斷、附和聲、即時字幕。程式與自動測試完成；實機確認免持問答、主動開口（12-02）、插話後從被打斷的時間點接著講（12-08）正常，附和聲／即時字幕**待實機驗收**、補話合併未專門實測（步驟見 `plan-freeform-conversation.md`）

### 語音模組之後要做（優先度低於路線圖）

- [ ] 尋找更好的語音辨識（STT）模型：目前 faster-whisper `medium`（`.env` 的 `WHISPER_MODEL_SIZE`）太容易辨識錯，例如把「芙寧娜」聽成「芙西」，有時還輸出簡體字。新模型要走 `backend/services/stt/` 的 provider 抽象層接入；引入新工具前先和使用者確認。
