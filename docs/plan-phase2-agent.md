# 第二階段計畫：思考循環＋MCP 工具

> 2026-12-11 定案，分支 `feat/agent-loop`。路線圖見 [CLAUDE.md](../CLAUDE.md#路線圖)。

## 目標

讓助理遇到不知道、做不到的事時，**先去查、去做**，而不是直接回答「不知道」。具體做法：

- 模型可以呼叫工具，看到結果後再思考下一步，直到完成任務。
- 介面上看得到她做了哪些步驟。
- 會改動東西的動作（寫入檔案、寄信、建立行程）一定先問使用者。

## 已定案的決定

| 項目 | 決定 | 原因 |
|---|---|---|
| 工具標準 | MCP，用官方 Python SDK `mcp` v2（2.3.x） | 開放標準，Google 等服務已提供現成的 server |
| 內建工具 | 自己用 Python 寫成 MCP server，跟著程式一起出貨 | 不依賴執行時臨時下載（使用者電腦上沒有 uv） |
| 網路搜尋 | 做成可插拔的 provider，先接 **Brave Search API** | 有官方 API、比較穩定；DuckDuckGo 是爬網頁，不適合商業產品 |
| 本地模型 | 改用 **`qwen3.5:9b`**（約 6.6GB） | qwen2.5:7b 的工具呼叫不穩定；Qwen3.5 原生支援工具呼叫，16GB 顯卡放得下（加上語音合成 2.4GB） |
| 檔案權限 | **預設不開**，使用者在設定裡逐一加入授權的資料夾 | 最安全，商業產品也該這樣設計 |
| Google | 這個階段**最後一步**接 Calendar，然後接 Gmail，用 Google 官方的遠端 MCP server | 先把代理迴圈做穩 |

## 架構

```
聊天介面 ←SSE→ 代理迴圈 backend/agent/
                 │  1. 模型回答，或決定呼叫工具
                 │  2. 唯讀工具直接執行；會改東西的工具先送確認卡片，等使用者允許
                 │  3. 把工具結果交給模型，回到 1（最多 N 輪，避免無限迴圈）
                 └─ MCP 連線管理 backend/mcp/
                      ├─ 內建：files（列出、讀取、搜尋；寫入要確認，只限授權資料夾）
                      ├─ 內建：web（抓網址內容；搜尋走 provider，先接 Brave）
                      ├─ 內建：time（現在時間、日期）
                      ├─ Google Calendar／Gmail（官方遠端 server，OAuth 2.0）
                      └─ 使用者自己新增的 MCP server（stdio 或 HTTP，設定格式參考 Claude Desktop）
```

SSE 事件沿用第一階段的格式，並新增：

| 事件 | 用途 |
|---|---|
| `thinking` | 模型的推理過程或中間想法（Qwen3.5、deepseek 推理模式會提供） |
| `tool_call` | 要呼叫哪個工具、帶什麼參數 |
| `confirm_request` | 需要使用者允許才能執行。使用者回覆走另一個 API：`POST /conversations/{id}/confirm` |
| `tool_result` | 工具回傳的結果摘要，或錯誤訊息 |

## 步驟（每步各自 commit、跑測試）

1. **模型 provider 支援工具呼叫**
   - OpenAI 相容的串流 `tools` 參數，把分段送來的工具呼叫重新拼回完整內容。
   - Ollama 和雲端共用同一套。
   - 實測 `qwen3.5:9b` 和 deepseek。
2. **資料庫支援工具紀錄**
   - 訊息新增 `tool` 角色，並在 `meta` 欄位記錄 assistant 發出的工具呼叫。
   - 用 SQLite 的 `user_version` 做資料遷移，舊對話不會遺失。
3. **MCP 連線管理＋內建工具**
   - 啟動時連上已啟用的 server，列出所有工具，提供統一的呼叫介面。
   - 內建 files、web、time 三個 server。
   - 單一 server 失敗不影響其他 server。
4. **代理迴圈**
   - 思考、呼叫工具、觀察結果。
   - 設定最大輪數和單一工具逾時；工具錯誤會回報給模型，讓模型自己決定下一步。
   - 一般助理的提示詞改成「先查再答」。
5. **確認機制**
   - 依照 MCP 工具上的 `readOnlyHint`、`destructiveHint` 決定要不要先問。
   - 等待確認時有逾時；使用者按停止時，視同拒絕。
6. **介面**
   - 工具步驟可以展開查看，並有確認卡片。
   - 設定裡新增「連接的應用程式」頁：管理授權資料夾、Brave key、自訂 MCP server。
7. **Google Calendar，然後 Gmail**
   - **這一步會停下來**，請使用者建立 Google Cloud 專案並取得 OAuth 憑證。
   - 先驗證 MCP v2 和 Google server 是否相容；不相容就改用相容的連線方式。

## 新增的依賴

- Python：`mcp`（官方 SDK）。抓網頁時，HTML 轉文字可能還需要一個小套件，會在第 3 步確認後再加。
- Ollama 模型：`qwen3.5:9b`。

## 需要使用者提供的東西

- **Brave Search API key**：到第 3 步時申請。免費額度和付費方式以 Brave 官方說明為準。
- **Google Cloud 專案與 OAuth 憑證**：到第 7 步時再請你操作。

## 風險與注意事項

- **Gmail 商業上架有門檻**：Gmail 讀信屬於 Google 的受限權限。自己用或少數測試者用沒問題，公開上架時 Google 會要求安全評估，可能要花錢、花時間。第 5 階段（產品化）前要確認清楚。
- **Google 的額度**：每個專案、每個產品每天 5,000 次請求，有些工具一次會算多次。
- **deepseek 的模型名稱**：官方文件說 `deepseek-chat` 從 2026-07 起會停用，新名稱是 `deepseek-v4-flash`。目前測試時舊名稱仍能使用，建議在設定裡換成新名稱。
- **Qwen3.5 的推理模式**：會讓第一個字出現得比較慢。可以考慮只在需要工具時開啟，第 1 步實測後再決定。
- **API key 的存放位置**：Brave key 跟現有的雲端模型 key 一樣，存在本機的 `data/settings.json`（不進 git），也可以用 `.env` 的 `BRAVE_API_KEY` 設定。

## 第 1 步實測結果（2026-12-11）

| 模型 | 工具呼叫 | 速度（模型已載入時） | 推理內容 |
|---|---|---|---|
| deepseek（雲端） | 正確 | 0.8 秒內決定要呼叫工具 | 沒有輸出 |
| `qwen3.5:9b`（本地） | 4 次都正確 | 0.3 秒出現第一個事件，1.0 秒完成；冷啟動載入約 46 秒 | 每次約 100 字，從 `reasoning` 欄位取得 |

**待處理**：Ollama 預設的 context 只有 **4096**，讀檔案或抓網頁的結果一長就會被悄悄截斷。第 3 步要調大，方法是設定 Ollama 的 `OLLAMA_CONTEXT_LENGTH`，或用 Modelfile 另外建一個模型；同時也要限制單一工具回傳的長度。

## 第 3 步實作紀錄（2026-12-11）

- **context 問題已解決**：本地 provider 的工具模式改走 Ollama 原生 `/api/chat`（`backend/services/llm/ollama_native.py`），每次請求都帶 `num_ctx`（`.env` 的 `OLLAMA_NUM_CTX`，預設 16384）。實測 `ollama ps` 顯示 16384，佔用 6.1GB。
  - 不能用 OpenAI 相容端點：它會忽略 `options`。
  - 不能用 `start.bat` 設定：使用者是用 Ollama 桌面程式在跑，start.bat 會直接跳過 Ollama 的啟動。
- **內建工具跑在同一個程序裡**：用 MCP v2 的 `Client(MCPServer)` 連線，不開子程序，也不需要額外下載。
- **已知限制**：網頁轉文字時，會優先取 `<main>`、`<article>` 的內容，但維基百科這類把語言清單放在 `<main>` 裡的網站，開頭仍然會有雜訊。要改善得做更完整的正文擷取，之後有需要再處理。
- **已知限制**：`fetch_url` 是先查 DNS 確認不是內網位址，再實際連線。理論上存在 DNS rebinding 的空窗期，可以趁這段空檔把網址改指到內網；要完全防堵，必須在連線時固定使用已經檢查過的 IP。產品化時處理。

## 進度（2026-12-12 全部完成）

| 步驟 | 狀態 |
|---|---|
| 1 模型支援工具呼叫 | ✅ |
| 2 資料庫存工具紀錄 | ✅ |
| 3 MCP 管理＋內建工具 | ✅ |
| 4 思考循環 | ✅ |
| 5 確認機制 | ✅ |
| 安全修正（插入的步驟） | ✅，見 `docs/SECURITY.md` |
| 6 介面 | ✅，已用瀏覽器加 qwen3.5:9b 實測：讀檔、寫檔確認、讀過檔案後連網的外送確認 |
| 7 Google Calendar、Gmail | ✅，使用者實機驗收：查行程、建立行程、讀信、寫草稿、確認卡片 |
| 連網確認改良（插入的步驟） | ✅，三條件規則、引用網址免確認、記憶回想工具 |

## 第 7 步實作紀錄（2026-12-12）

- **相容性**：`mcp` v2 的客戶端可以直接連 Google 的 Streamable HTTP server；`tools/list` 不需要登入，工具都有正確的唯讀／破壞性標註。
- **端點**：使用 `/mcp/v1self`。完整版 `/mcp/v1` 的寄信、回覆、轉寄、刪除行程需要 MCP 表單確認（elicitation），之後要支援時再接到我們的確認卡片。
- **登入**：Google 不支援 MCP 的動態用戶端註冊，所以 OAuth 自己做：電腦版應用程式用戶端、PKCE、`127.0.0.1` 一次性回呼、`state` 驗證、5 分鐘逾時。用戶端必須勾選「Use this client for an AI-powered agent」。
- **執行中加入 server**：`ToolManager` 改成每個 server 由自己的 task 開關連線（MCP 連線必須由開啟它的 task 關閉），登入完成後不用重開後端。
- **撤銷的範圍**：撤銷任何一個 token，會撤銷同一帳號在同一用戶端上的全部授權。開發測試時撤銷測試 token，把正式 app 的登入也一起撤銷了。
- **log**：MCP 套件建立內建 server 時會把全域 log 設成 INFO，導致每個 HTTP 請求都被印出來；內建 server 改傳 `log_level="WARNING"`。
- **驗收觀察**：沒有 Brave key 時，模型會自己拼湊 Google 新聞搜尋網址，甚至猜文章網址（404）。提示詞已加上「不要猜網址」。

## 驗證

- 自動測試：用假的模型和假的 MCP server，驗證迴圈、確認、逾時、錯誤、資料遷移。
- 實測：
  - 「我的下載資料夾裡最大的 PDF 是哪個？」測讀檔。
  - 「幫我查明天台北天氣」測搜尋。
  - 「把這段整理成筆記存到 X」測寫入要確認。
  - 本地 qwen3.5:9b 和 deepseek 都要測。
