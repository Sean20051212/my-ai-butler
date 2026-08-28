# 自由對話（非回合制）重建計畫

> 目標：打破「你一句、她一句」的僵硬回合制 —— 使用者指出這是「僞人感」的**結構性**根源。
> 決策（2026-08）：走**混合路線**（先做半雙工體感升級、後端架構預留全雙工），主動性設**適度**（偶爾主動、可沉默）。

## 現況架構（回合制 / 半雙工）

- **前端**：VAD 偵測到「講完一句」（`_onSpeechEnd`）→ 錄一整段 → 送後端二進位。`_awaitingResponse` 旗標在她回覆期間閘住麥克風（除非開 `bargeIn`），`turn_end` 才解閘。
- **後端 `ws.py`**：收到 utterance → `start_turn(text)` → 取消任何 in-flight turn → 跑一次 `run_turn_streaming`。**一段語音 = 一輪回覆**。
- **記憶**：`_prepare_messages` 只用**當下單句** `memory.query(message)` 做 RAG 檢索。
- **本質**：嚴格輪替、她永遠被動應答；不會 backchannel（嗯嗯）、不會沉默思考、不會主動起話。

## 目標架構

引入**後端 `ConversationManager`**（每連線一個），把「何時開口」的決策從 `ws.py` 抽出來集中管理。`ws.py` 從「直接 `start_turn`」改成「把事件餵給 manager，由 manager 決策」。這是「預留全雙工」的骨幹 —— 未來要升級成串流 STT / 重疊處理，只需替換 manager 內的決策與輸入源，協定與前端不必重寫。

決策點（manager 內、可插策略）：
- `on_user_utterance(text)` → respond / 併入待處理脈絡（continuation）/ 忽略
- `on_idle_tick()` → 是否主動起話（機率 + 冷卻 + 心情/能量 gate）
- 輸出一律走既有 `run_turn_streaming` 串流管線。

## 分階段實作

### Phase 0 — 記憶檢索改滾動脈絡（低風險、自成一體、任何路線都需要）
`memory.query` 現在只吃單句 → 改吃「最近數輪的滾動窗口」。最小做法：查詢文字 = 近 N 輪 user 訊息 + 當前 message 串接，讓 RAG 依對話脈絡而非孤句檢索。可獨立測試，不動輪替。**← 先做這個。**

### Phase 1 — 後端 ConversationManager（全雙工骨幹，行為先保持不變）
建立 manager + 把 `ws.py` 的 turn 決策委派給它。初版決策等同現況（收到 utterance 立即回覆），但狀態機、決策 seam、idle timer 掛勾都先建好。行為不變、可回歸測試。

### Phase 2 — 半雙工體感升級
- **連續補話併入同脈絡**：短時間（<~1.5s）內到達的新 utterance，若上一輪尚未實質開口，合併成同一 context 再回應（避免她搶答）。
- **端點偵測調校**：縮短 `misses`/`graceMs` 讓自然停頓更快判定，用 continuation 窗口避免硬切。

### Phase 3 — 適度主動性（idle proactive initiation）
後端 idle timer：距上次互動 > N 秒且無 in-flight turn → manager 以**機率 + 長冷卻（~40–90s）+ 心情/能量 gate** 生成一句主動開場（走同一串流管線，system prompt 指示「主動起話」）。「適度」= 冷卻長、可沉默。前端免持模式已常開麥，需能顯示她主動說的話。

### Phase 4（延後，全雙工才做）
串流 / 漸進式 STT、backchannel（嗯嗯／真的嗎）、你我同時說話的重疊處理。faster-whisper 目前一次一整段，此階段需改串流或換 STT，本地延遲/CPU 風險最高 —— 故延後，但 Phase 1 的 manager 架構已為它預留。

## 相依性備忘
- Phase 3 依賴 Phase 1 的 manager 與 idle timer。
- Phase 0 完全獨立，先做。
- 記憶「固化迴圈」與「影片學習」是另一條線（見 `plan-dialogue-naturalness.md` / roadmap），與本計畫共用記憶結構，動記憶時一併考量。
