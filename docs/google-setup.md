# 連接 Google 日曆與 Gmail

> 2026-12-11 建立，依據 Google 官方文件〈Configure the Google Workspace MCP servers〉整理。Google 的介面常改版，按鈕名稱可能略有不同，以畫面為準。

my-ai-butler 透過 Google 官方的遠端 MCP server 存取你的日曆和 Gmail。你需要先在 Google Cloud 建立一個屬於自己的 **OAuth 用戶端**，程式才能請你登入。整個過程大約 10 分鐘，不需要付費。

## 會用到的服務與權限

| 服務 | 要啟用的 API | 程式要求的權限 |
|---|---|---|
| Google 日曆 | `calendar-json.googleapis.com`、`calendarmcp.googleapis.com` | 日曆清單（唯讀）、空閒時段、行程讀寫 |
| Gmail | `gmail.googleapis.com`、`gmailmcp.googleapis.com` | 讀信、寫草稿、修改標籤與移到垃圾桶 |

目前使用 Google 的 `v1self` 端點：**不能直接寄信、回覆、轉寄，也不能刪除行程**。助理寫的信會存成草稿，由你自己到 Gmail 寄出。

## 方法一：個人模式快速設定（建議）

Google 為「只有自己用」的情況提供快速設定，不需要另外設定同意畫面，也不需要應用程式審查。

1. 打開 Google Cloud Console，找到 Workspace MCP 的 **Personal mode onboarding**（官方文件 [Configure the Google Workspace MCP servers](https://developers.google.com/workspace/guides/configure-mcp-servers) 裡有直接連結）。
2. 選擇或建立一個專案。
3. 輸入用戶端名稱，例如 `my-ai-butler`。
4. **應用程式類型選「電腦版應用程式」（Desktop app）**。
5. 確認 **「Use this client for an AI-powered agent」有勾選**（預設已勾）。沒勾的話，Google 的 MCP server 會拒絕請求。
6. 同意 Google API Services User Data Policy，按 Continue。Google 會自動啟用上表的 API，並建立用戶端。
7. 複製畫面上的 **用戶端 ID** 和 **用戶端密碼**。

## 方法二：手動設定

快速設定找不到或無法使用時：

1. 在 Google Cloud Console 建立專案。
2. **API 和服務 → 程式庫**：啟用上表的 4 個 API。
3. **Google Auth Platform → 品牌**：填應用程式名稱（例如 `my-ai-butler`）和你的信箱。
4. **目標對象**：選「外部」，並在「測試使用者」加入**你自己的 Google 帳號**。
5. **資料存取 → 新增或移除範圍 → 手動新增範圍**，加入：
   ```
   https://www.googleapis.com/auth/calendar.calendarlist.readonly
   https://www.googleapis.com/auth/calendar.events.freebusy
   https://www.googleapis.com/auth/calendar.events.readonly
   https://www.googleapis.com/auth/calendar.events
   https://www.googleapis.com/auth/gmail.readonly
   https://www.googleapis.com/auth/gmail.compose
   https://www.googleapis.com/auth/gmail.modify
   ```
6. **用戶端 → 建立用戶端**：類型選「**電腦版應用程式**」，並勾選「**Use this client for an AI-powered agent**」。
7. 複製 **用戶端 ID** 和 **用戶端密碼**。

測試模式下，Google 的授權可能每 7 天就會失效，失效後到設定重新連接即可。

## 填進程式

1. 打開專案根目錄的 `.env`，填入：
   ```
   GOOGLE_CLIENT_ID=你的用戶端 ID
   GOOGLE_CLIENT_SECRET=你的用戶端密碼
   ```
   `.env` 不會被 git 追蹤，不要把這兩個值貼到其他地方。
2. 重新啟動後端（關掉後端視窗，重跑 `start.bat`）。
3. 在程式的 **設定 → 連接的應用程式 → Google 日曆與 Gmail**，按「連接」。
4. 瀏覽器會打開 Google 登入頁。登入後**勾選所有權限**，看到「可以關閉這個分頁」就完成了。

登入後的長期授權存在 `data/google_token.json`（不會進 git）。按「中斷 Google 連接」會向 Google 撤銷授權並刪除這個檔案。

## 常見問題

| 狀況 | 原因 |
|---|---|
| 登入頁顯示「存取權遭拒」或「這個應用程式未經驗證」 | 手動設定時沒有把自己加進測試使用者。未經驗證的警告可以按「繼續」 |
| 連接成功，但使用工具時出現 401／403 | 少啟用了某個 API（產品 API 和 MCP API 都要），或用戶端沒勾「AI-powered agent」 |
| 狀態顯示「登入已失效或被撤銷」 | 測試模式的授權過期，或你在 Google 帳號裡撤銷了授權。重新連接即可 |

## 商業上架前要處理的事

- 現在的做法是每個使用者自己建立用戶端，只適合開發和自用。正式上架時，要改成程式自己的用戶端，並通過 Google 的應用程式審查。
- `gmail.readonly`、`gmail.modify` 屬於 Google 的**受限範圍**。公開上架需要第三方安全評估，可能要花錢、花時間。
- refresh token 目前以明文存在本機，和 API key 一樣，產品化時要改用 Windows 的加密儲存機制（見 `docs/SECURITY.md`）。
