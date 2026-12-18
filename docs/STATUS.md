# my-ai-butler：專案現況

> 更新日期：2026-12-18 ・ 分支 `feat/persona` ・ 測試 453 個全數通過
> 寫給第一次接觸這個專案的工程師。路線圖在 [CLAUDE.md](../CLAUDE.md#路線圖)，各階段的設計與實測在 `docs/plan-phase*.md`，訓練過程、環境踩坑等細節在 [PROJECT-NOTES.md](PROJECT-NOTES.md)。

## 這是什麼

一個跑在 Windows 上的**本機 AI 助理**，目標是能幫你操作電腦、處理工作。參考對象是 Meta 的 MUSE，差別在代理跑在你自己的電腦上，不靠雲端 VM。

- **主體是聊天介面**：像 Claude、ChatGPT 的桌面程式，有對話列表、Markdown 串流回答、模型切換。
- **會做事**：思考循環加上 MCP 工具，可以查時間、讀網頁、搜尋、讀寫你授權的資料夾、查 Google 日曆和 Gmail。改動東西前一定先問你。
- **會記得**：分層長期記憶，每輪回答後自動整理，下次對話會參考。
- **助理永遠是一個角色**：預設是「個人管家」，可以寫自己的角色卡，放上 Live2D 模型或圖片。角色會依回答的情緒換表情、唸出回答的重點，也可以直接用講的跟它說話。角色只決定名字、個性、說話方式和外觀，安全規則由程式另外加上，角色卡不能改。

設計原則是**盡量在本機跑**：語言模型、語音、記憶、對話紀錄都可以留在自己的電腦上。需要更聰明的回答時，可以切換到雲端模型。

## 一輪對話怎麼跑

**聊天介面（主視窗）**：

```mermaid
flowchart LR
    Mic[🎤／🎧 麥克風<br/>能量偵測] -->|POST /stt| STT[faster-whisper<br/>轉台灣正體]
    STT --> Send
    Key[打字] --> Send[送出訊息]
    Send -->|POST /conversations/id/messages<br/>SSE 串流| Agent[思考循環<br/>backend/agent.py]
    Mem[(分層記憶<br/>SQLite + ChromaDB)] --> Agent
    Agent <-->|MCP| Tools[工具<br/>檔案／網頁／時間／Google]
    Agent --> Reply[回答<br/>Markdown]
    Agent --> Voice[隱藏的語音區塊<br/>情緒＋口頭摘要]
    Voice --> Panel[右上角角色小框<br/>換表情]
    Voice -->|POST /tts 一句一句| TTS[CosyVoice<br/>WSL]
    TTS --> Panel
    Reply --> Cons[記憶整理<br/>回答後]
    Cons --> Mem
```

1. 送出訊息後，後端先存進 SQLite，再組提示詞：**固定規則 → 角色卡 → 回答格式**，加上相關記憶和最近的對話（`backend/services/llm/prompts.py`）。
2. 思考循環決定要不要用工具，看完結果再繼續想，最多 8 輪。會改東西的動作、讀過私人資料後要連網的動作，都會先跳確認卡片（`backend/confirmations.py`）。
3. 回答用 Server-Sent Events 逐字串流到介面，中途可以停止，已寫出的部分會保存。
4. 回答最後附一段隱藏的 `<voice emotion="…">口頭摘要</voice>`，在串流時就拆掉，畫面上看不到（`backend/persona/voice.py`）。情緒拿去換角色表情；打開「語音合成」時，口頭摘要拿去唸。模型漏掉這段時，改唸回答的第一句。
5. 回答完成後，記憶整理模型會挑出值得記住的事寫進記憶，回答下方顯示「已更新記憶」。

**桌面角色視窗（舊的語音路線，`/ws`）**：Live2D 角色獨立成一個透明視窗，用講的對話，不能用工具。和主視窗用同一張角色卡、同一份記憶，但對話紀錄是分開的。

```mermaid
flowchart LR
    Mic[麥克風] -->|偵測到講完一句| STT[語音辨識<br/>faster-whisper]
    STT --> CM[對話管理<br/>ConversationManager]
    Mem[(長期記憶)] --> LLM
    Vis[螢幕感知<br/>DOM / 無障礙樹 / VLM] --> LLM
    CM --> LLM[語言模型]
    LLM -->|邊生成邊切句| Seg[斷句]
    Seg -->|每句平行合成| TTS[語音合成<br/>CosyVoice2]
    TTS -->|依序播放| UI[角色視窗<br/>Live2D 對嘴]
```

這條路線的重點是**串流**：語言模型每生成完一句，那句就馬上送去合成，所以第一句話出來的速度只取決於「第一句」。

## 技術組成

| 部分 | 用什麼 | 跑在哪 |
|---|---|---|
| 聊天介面 | Electron + React 18 + Vite + TypeScript（`ui/`）；`contextIsolation` + `sandbox` + CSP | Windows |
| Live2D | PixiJS v8 + untitled-pixi-live2d-engine（Cubism 5），`vendor/live2d/`，主視窗和角色視窗共用 | Windows |
| 後端 | Python FastAPI，本機通行碼保護所有路由 | Windows，port 8000 |
| 對話紀錄 | SQLite（`data/conversations.db`） | Windows |
| 角色卡 | JSON＋圖片＋Live2D 模型，存在 `data/personas/`（不進 git） | Windows |
| 長期記憶 | SQLite（`data/memory.db`）＋ ChromaDB 向量索引；向量模型預設本機 `nomic-embed-text`，可改遠端 | Windows |
| 工具 | MCP：內建檔案、網頁與搜尋（Brave）、時間、記憶；Google 官方遠端 MCP（日曆、Gmail） | Windows／Google |
| 語言模型 | Ollama（建議 `qwen3.5:9b`）；也可切換到任何 OpenAI 相容的雲端 API | Windows，port 11434 |
| 語音辨識 | faster-whisper `medium`，主視窗和角色視窗共用一份 | Windows（GPU） |
| 語音合成 | CosyVoice2-0.5B 微調聲線，常駐 HTTP 服務 | WSL2（Ubuntu），port 9880 |
| 螢幕感知 | Playwright（網頁 DOM）→ pywinauto（桌面 UI）→ VLM 截圖辨識 | Windows |

硬體：RTX 5070 Ti（16GB）。語言模型和語音合成可以同時放在這張顯卡上（合成約佔 2.4GB）。

**架構慣例**：語言模型、語音合成、語音辨識、螢幕感知都是「可插拔」的。每一種有一個抽象基底類別，再由 factory 依環境變數選擇實作，程式碼在 `backend/services/`。新增工具、路由、視窗之前，先讀 [SECURITY.md](SECURITY.md)。

## 進度

| 階段 | 內容 | 狀態 |
|---|---|---|
| 1 | 聊天介面：對話列表、Markdown 串流、停止、保存、模型切換、設定頁 | ✅ 2026-12-11 |
| 2 | 大腦：思考循環、MCP 工具、確認機制、Google 日曆與 Gmail、安全修正 | ✅ 2026-12-12 |
| 3 | 分層記憶：常駐摘要、關聯資料、事件紀錄、每輪自動整理、設定頁管理 | ✅ 2026-12-16 合併 |
| 4 | 角色與語音：角色卡、編輯器、右上角角色小框（圖片／Live2D）、語音合成、語音輸入 | ✅ 程式完成（2026-12-18），Electron 實機驗收中 |
| 5 | 瀏覽器與操作電腦 | 📋 下一步 |
| 6 | 產品化：安裝檔、後端打包、移除寫死的路徑、自動更新 | 📋 |

第 4 階段的細節和每一步的實測見 [plan-phase4-persona-voice.md](plan-phase4-persona-voice.md)。

### 之後要做（不在主線上）

- **換更準的語音辨識**：faster-whisper `medium` 容易聽錯，要從語音辨識的 provider 抽象層換掉。
- **角色工作坊**：分享角色卡，需要雲端服務，排在產品化之後。
- **把人格練進模型（LoRA）**、**語音合成再加速（TensorRT）**：見 PROJECT-NOTES.md 第 4、5 章。
- **更遠的想法**：唱歌、聽影片或其他人的聲音（含分辨是誰在說話）。

## 已知問題

**主視窗的角色與語音**
- **模型常漏掉語音區塊**：`qwen2.5:7b` 常常不附口頭摘要和情緒，這時表情不換、只唸第一句。`qwen3.5:9b` 和 DeepSeek 好很多。
- **Live2D 模型的浮水印**：桌面角色視窗會把芙寧娜脖子上的浮水印藏起來，主視窗小框目前還會顯示。
- **小框和桌面角色視窗同時開**：同一個模型會載入兩份，多佔一份顯示記憶體。
- **語音辨識的提示詞還是舊名字**：`WHISPER_INITIAL_PROMPT` 的預設值（`backend/config.py`）是「芙寧娜、芙卡洛斯」，會讓辨識偏向這兩個名字，之後改成跟著目前的角色。
- **麥克風的能量門檻沿用角色視窗的設定**：太容易誤觸發或聽不到時要調整（`ui/src/voiceInput.ts`）。開發者主控台會有一行 ScriptProcessor「已淘汰」的警告，功能正常。

**桌面角色視窗（舊的語音路線）**
- **打斷功能預設關閉，要戴耳機**：麥克風沒開回音消除，用喇叭時角色自己的聲音會被收進去而誤打斷。
- **附和聲、即時字幕還沒實機驗收**，補話合併也還沒專門測過（見 [plan-freeform-conversation.md](../plan-freeform-conversation.md)）。
- **想恢復預設表情時會換成隨機表情**：它呼叫不帶參數的 `expression()`，之後整理這個視窗時要改。主視窗用的是 `resetExpression()`，沒有這個問題。

**其他**
- **改完前端不要按 `Ctrl+R`**：重新載入後角色會沒聲音，要用 `start.bat` 完整重開。
- **很短的字會變氣音**：像「嗨」這種單一感嘆詞，有時會被合成成吐氣聲。主視窗會把太短的句子併進下一句來避開。
- **除錯紀錄**：後端寫進 `logs/backend.log`，角色視窗寫進 `logs/frontend.log`（不進 git）。主視窗的錯誤要開開發者工具看。

## 怎麼跑起來

需要：Windows + WSL2（Ubuntu，裡面有 `cosyvoice` conda 環境和微調好的模型）、Ollama、Python、Node.js。

```bat
copy .env.example .env   & REM 依註解填好設定
ollama pull qwen3.5:9b
ollama pull nomic-embed-text
pip install -r requirements.txt
pip install -r requirements-optional.txt   & REM 語音輸入、螢幕感知
npm install
start.bat
```

`start.bat` 會依序啟動 Ollama → WSL 的語音合成服務（等健康檢查通過，約 30–60 秒）→ 後端 → 建置聊天介面並開啟 Electron 視窗。語音合成沒起來也能聊天，只是角色沒有聲音；朗讀時會跳出提示。

開發聊天介面時：後端另外啟動，再執行 `npm run dev`（Vite 熱更新 + Electron）。

跑測試：`python -m pytest`，前端型別檢查：`npm run typecheck`（CI 也會在 push 時跑同一套測試）。測試會把對話、設定、記憶都換成暫存檔（`tests/conftest.py`），不會碰到 `data/`。

**注意**：語音合成的模型權重、芙寧娜的 Live2D 模型和角色卡都**不在 repo 裡**。素材來自遊戲，僅供個人使用，不會進商業版。在其他機器上要有聲音，必須自己準備 CosyVoice 環境和模型，或另外實作一個語音合成 provider。

## 專案現況備註

- 2026-08-28 之後停了約 3 個月，2026-12-01 重新開工，完成自由對話 Phase 2–4。
- 2026-12-08 把 `feat/voice-input-foundation` 合併回 `main`，之後的開發從 `main` 開新分支。
- 2026-12-11 重新定位為「能做事的 AI 助理」，之後一個階段一個分支：`feat/app-shell`、第 2 階段、第 3 階段（記憶）都已合併；第 4 階段在 `feat/persona`。
- 2026-12-18 第 4 階段程式完成。Electron 實機已確認：角色小框顯示 Live2D、麥克風辨識、朗讀出聲。實機抓到並修好「視窗失焦後角色不再出聲」。
