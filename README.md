# LINE 餐廳訂位延伸作業

Flask + SQLite + LINE Messaging API。沿用原本的 `/callback` Webhook、簽章驗證、Reply API 與既有 .env。後台僅綁定 127.0.0.1:5001。

## 功能

- 2 人桌 A01–A06、4 人桌 B01–B06；每筆訂位一張相應桌型，1–4 人。
- 午餐 11:30–14:30，晚餐 17:00–20:00；用餐 90 分鐘。可入座時段為 11:30、12:00、12:30、13:00、17:00、17:30、18:00、18:30。
- 候補依日期、時段、桌型用 `deque` 排隊。取消後保留 10 分鐘，逾時遞補下一人。保留桌不可被其他人訂走。
- 提醒與保留到期用 `heapq`；重啟時從 SQLite 重建。訂位與電話索引用 `dict`。

## 安裝與執行

在 VS Code PowerShell：

```powershell
Set-Location 'E:\line_restaurant 12-04'
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

保留現有 `.env` 憑證。新增 `ADMIN_LINE_USER_ID`（管理員 LINE userId）與 `DASHBOARD_ADMIN_TOKEN`（自行設定強密碼）。正式環境不要設 `TEST_NOTIFICATIONS=1`。

三個終端機分別執行：

```powershell
.\.venv\Scripts\python.exe app.py
.\.venv\Scripts\python.exe dashboard.py
ngrok http 5000
```

LINE Webhook URL 使用 ngrok 的 HTTPS 網址加 `/callback`。後台：<http://127.0.0.1:5001/>。

## LINE 指令

```text
使用說明
訂位 2026-12-24 18:00 2 測試01 0900-000-001
查詢 R0001
查詢 0900-000-001
查詢 W0001
取消 R0001
取消 W0001
確認 W0001
放棄 W0001
設定時間 2026-12-24 11:00
恢復真實時間
```

客滿後輸入 `候補`。遇重複訂位輸入 `確認` 或 `取消`。也可依序輸入 `訂位`、日期、時間、人數、姓名、電話。時間管理指令只對 `ADMIN_LINE_USER_ID` 開放。

## 測試與 GitHub

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

測試使用獨立的 `test-run.db`，不改正式資料庫。測試通知模式 `TEST_NOTIFICATIONS=1` 避免 Push 額度消耗。`.env`、資料庫、備份與日誌被 `.gitignore` 排除。本作業已建立獨立的 12/4 GitHub 儲存庫，與原本 11/27 專案分開。

## 繳交文件

- [測試報告](測試報告.md)：T01～T19、B1、B2 的操作、預期、實際結果與截圖檔名。
- [實際測試截圖](https://github.com/stxrduzz404/line-restaurant-booking-2026-12-04/tree/main/evidence)：真實 LINE 對話、推播與後台畫面。
- [資料結構分析](資料結構分析.md)：Queue、Min-Heap、Hash Table 與持久化流程。
- [手動測試指南](手動測試指南.md)：逐題可複製指令。
- [自動化測試結果](自動化測試結果.txt)：4 個測試方法的實際執行紀錄。
- [AI 協作紀錄](AI協作紀錄.md)與[個人心得](個人心得.md)。

GitHub 儲存庫：https://github.com/stxrduzz404/line-restaurant-booking-2026-12-04

