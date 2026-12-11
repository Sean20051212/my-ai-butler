# 連接 Google 日曆與 Gmail

> 2026-12-11 建立，依據 Google 官方文件〈Configure the Google Workspace MCP servers〉整理。Google 的介面常改版，按鈕名稱可能略有不同，以畫面為準。

my-ai-butler 透過 Google 官方的遠端 MCP server 存取日曆和 Gmail，所以需要一個 Google 的 **OAuth 用戶端**，程式才能請使用者登入。

## 這個用戶端是誰的

這份文件建立的是 **my-ai-butler 這個應用程式正式的 OAuth 用戶端**，由開發者建立一次就好，不是每個使用者都要建一個。

| 階段 | 用戶端的狀態 | 誰能登入 |
|---|---|---|
| 開發中（現在） | 測試模式（Testing），用戶端 ID 和密碼放在開發者的 `.env` | 只有加進「測試使用者」的帳號，最多 100 個 |
| 正式上架 | 送 Google 審查，通過後改成正式版（In production），用戶端 ID 內建進安裝檔 | 任何人，按「連接」、登入、同意就完成，跟 Claude 的連接器一樣 |

所以請用下面的**手動設定**。Google 另有一種「個人模式」快速設定，但它建出來的用戶端只能給建立者自己的帳號用，以後不能拿去送審，這裡不採用。

## 會用到的服務與權限

| 服務 | 要啟用的 API | 程式要求的權限 |
|---|---|---|
| Google 日曆 | `calendar-json.googleapis.com`（Google Calendar API）<br>`calendarmcp.googleapis.com`（Calendar MCP API） | 日曆清單（唯讀）、空閒時段、行程讀寫 |
| Gmail | `gmail.googleapis.com`（Gmail API）<br>`gmailmcp.googleapis.com`（Gmail MCP API） | 讀信、寫草稿、修改標籤與移到垃圾桶 |

每個服務的**產品 API 和 MCP API 都要啟用**，少一個都會失敗。

目前使用 Google 的 `v1self` 端點：**不能直接寄信、回覆、轉寄，也不能刪除行程**。助理寫的信會存成草稿，由使用者自己到 Gmail 寄出。

## 設定步驟（約 15 分鐘，免費）

### 1. 建立專案

1. 打開 [Google Cloud Console](https://console.cloud.google.com/)，用你的 Google 帳號登入。
2. 上方的專案選單 → **新增專案**。名稱建議用 `my-ai-butler`，之後送審時使用者會看到這個應用程式名稱（專案名稱本身使用者看不到）。
3. 建立完成後，確認上方已切換到這個專案。

### 2. 啟用 API

1. 左側選單 → **API 和服務** → **程式庫**。
2. 依序搜尋並啟用上表的 4 個 API：
   - Google Calendar API
   - Google Calendar MCP API
   - Gmail API
   - Gmail MCP API

   搜尋時找不到 MCP API 的話，可以改搜尋服務名稱，例如 `calendarmcp`。

### 3. 設定同意畫面（Google Auth Platform）

使用者登入時會看到這個畫面。

1. 左側選單 → **Google Auth Platform**（或「OAuth 同意畫面」）。第一次進入會要求你先「開始設定」。
2. **品牌（Branding）**：
   - 應用程式名稱：`my-ai-butler`
   - 使用者支援電子郵件：你的信箱
   - 開發人員聯絡資訊：你的信箱
3. **目標對象（Audience）**：
   - 選「**外部（External）**」。個人帳號沒有「內部」選項，這是正常的。
   - 發布狀態保持「**測試中（Testing）**」。
   - 在「**測試使用者**」加入你自己的 Google 帳號（要用來登入的那個）。
4. **資料存取（Data Access）** → **新增或移除範圍** → **手動新增範圍**，貼上下面 7 行，然後儲存：
   ```
   https://www.googleapis.com/auth/calendar.calendarlist.readonly
   https://www.googleapis.com/auth/calendar.events.freebusy
   https://www.googleapis.com/auth/calendar.events.readonly
   https://www.googleapis.com/auth/calendar.events
   https://www.googleapis.com/auth/gmail.readonly
   https://www.googleapis.com/auth/gmail.compose
   https://www.googleapis.com/auth/gmail.modify
   ```
   Google 會把它們分成「敏感」和「受限」範圍，測試模式下不影響使用。

### 4. 建立用戶端

1. **Google Auth Platform** → **用戶端（Clients）** → **建立用戶端**。
2. 應用程式類型選「**電腦版應用程式（Desktop app）**」，名稱填 `my-ai-butler desktop`。
3. **勾選「Use this client for an AI-powered agent」**。這一項一定要勾，沒勾的話 Google 的 MCP server 會拒絕請求，而且建立後如果不能修改，就只能重建一個用戶端。
4. 建立後，複製 **用戶端 ID** 和 **用戶端密碼**。

電腦版應用程式不需要設定重新導向網址：程式登入時會在本機 `127.0.0.1` 開一個臨時的接收埠，Google 允許電腦版應用程式這樣做。

### 5. 填進程式

1. 打開專案根目錄的 `.env`，填入：
   ```
   GOOGLE_CLIENT_ID=你的用戶端 ID
   GOOGLE_CLIENT_SECRET=你的用戶端密碼
   ```
   `.env` 不會被 git 追蹤。不要把這兩個值貼到聊天、issue 或其他地方。
2. 重新啟動後端（關掉後端視窗，重跑 `start.bat`）。
3. 在程式的 **設定 → 連接的應用程式 → Google 日曆與 Gmail**，按「連接」。
4. 瀏覽器會打開 Google 登入頁：
   - 出現「**Google 尚未驗證這個應用程式**」是正常的（還沒送審），按「**繼續**」。
   - **勾選所有權限**，沒勾的服務不會被連接。
   - 看到「可以關閉這個分頁」就完成了。

登入後的長期授權存在 `data/google_token.json`（不會進 git）。按「中斷 Google 連接」會向 Google 撤銷授權並刪除這個檔案。

## 常見問題

| 狀況 | 原因與處理 |
|---|---|
| 登入頁顯示「存取權遭拒」（403 access_denied） | 登入的帳號不在測試使用者名單裡。到「目標對象」加入 |
| 登入頁顯示「redirect_uri_mismatch」 | 用戶端類型選成了「網頁應用程式」。重建一個「電腦版應用程式」用戶端 |
| 連接成功，但使用工具時出現 401／403 | 少啟用了某個 API（產品 API 和 MCP API 都要），或用戶端沒勾「AI-powered agent」 |
| 大約一週後顯示「登入已失效或被撤銷」 | 測試模式的授權約 7 天會過期，到設定重新連接即可。正式上架後不會有這個問題 |

## 正式上架時要做的事

這部分排在第 5 階段（產品化），這裡先記下來：

1. **內建用戶端**：把用戶端 ID 和密碼改成內建在安裝檔，使用者不需要再碰 `.env`。
   - 電腦版應用程式的密碼放進安裝檔，是 Google 允許的做法：Google 不把它當成真正的機密，安全性靠 PKCE 保護（程式已實作）。
   - 開發者自己仍然可以用 `.env` 覆蓋，方便測試。
2. **送審**：在 Google Auth Platform 把發布狀態改成「正式版」並送審。需要準備：
   - 應用程式首頁和隱私權政策的網址；
   - 說明每個權限的用途，並提供示範影片；
   - Gmail 的 `gmail.readonly`、`gmail.modify` 屬於**受限範圍**，還要通過第三方安全評估（CASA），可能要花錢、花時間。確切的費用和時程，送審前要查 Google 當時的規定。
3. **可以分批上架**：日曆的權限只是「敏感」範圍，審查門檻比 Gmail 低。可以先開放日曆，Gmail 等安全評估通過後再開放。
4. **加密儲存**：refresh token 目前以明文存在本機，要改用 Windows 的加密儲存機制（見 `docs/SECURITY.md`）。
