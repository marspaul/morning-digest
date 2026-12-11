# 晨報 morning-digest

每天早上抓 RSS，用 Gemini 依興趣挑文章，產生含全文和灰階圖片的 EPUB，給電子紙閱讀器和 Calibre 看。

流程：抓 RSS → Gemini 打分數（沒 key 就用關鍵字）→ 每類最多 10 篇、總共最多 50 篇 → 抓全文與圖片 → Gemini 寫中文標題與摘要 → EPUB → 上傳 Google Drive

## 每天怎麼跑

| 時間（台灣） | 在哪 | 做什麼 |
|---|---|---|
| 06:20 | GitHub Actions（`.github/workflows/digest.yml`） | 產生晨報，上傳到 Google Drive 的 `晨報/`，刪除超過 14 天的晨報 |
| 09:10 | Windows 工作機（MAV-LAPTOP）的工作排程器「晨報同步」 | 雲端沒有今天的晨報就補跑 workflow，再 `rclone sync` 把 `晨報/` 同步到 `D:\晨報\`，用 Calibre 開 |

GitHub 排程常常延遲，實測 2026-12-09、12-10 分別晚了約 8 小時和 12 小時（14:49、18:29 才跑）。所以本機同步會檢查並補跑；延遲的排程到了以後，如果雲端已經有今天的晨報就跳過，不會再多產生一份（手動觸發不受影響）。筆電沒開的日子就靠排程，只是時間不固定。

## 分類與來源

- 分類：LLM、嵌入式、AI、3C、遊戲、股市、加密貨幣（`config.yaml` 的 `categories`、`interests`），分類由 Gemini 依內容判斷，跟文章來自哪個網站無關
  - LLM：模型與產品本身的消息（Claude、Gemini、ChatGPT、Grok、DeepSeek…）；AI：晶片、邊緣 AI、產業與政策
- 來源：`config.yaml` 的預設來源（含 Hacker News 上 LLM 關鍵字、30 分以上的貼文），加上 Feedly 匯出的訂閱（`feedly.opml`）
- 試過但拿掉的：Threads（用 RSSHub 抓得到，但內容多半是業配）、Reddit（官方 API 要審核，RSS 被擋）
- `opml_skip_folders`：不讀的 Feedly 資料夾（2ch、攝影、旅遊…）
- `exclude_feeds`：網址含這些字的來源不抓。36氪會擋自動程式，已排除
- `site_containers`：全文會混進「相關新聞」的網站，指定文章本體的 XPath（目前是 Yahoo）

## 檔案

| 檔案 | 用途 |
|---|---|
| `config.yaml` | 興趣、分類、來源、篩選數量、圖片、上傳位置（會公開在 GitHub） |
| `feedly.opml` | Feedly 匯出的訂閱，**不進 repo**，雲端版放在 Secret |
| `secrets.env` | Gemini API key（從 `secrets.env.example` 複製），**不進 repo** |
| `out/` | 本機跑的 EPUB，超過 14 天自動刪除 |
| `state/seen.json` | 已讀紀錄的本機暫存，正本在 Drive 的 `晨報/.state/seen.json` |
| `logs/` | 本機執行紀錄；`sync.log` 是每天同步的紀錄 |

## 晨報內容處理

- 檔名 `digest-YYYYMMDD.epub`；同一天重跑會變成 `digest-YYYYMMDD-HHMM.epub`，不會覆蓋
- 書籍 ID 用檔名，Calibre 不會把同一天的不同檔案當成同一本
- 全文會清掉：重複的標題、文末「延伸報導／延伸閱讀」、▂ 這類顯示不出來的方塊字
- 表格改從原網頁重建（每格只留文字和第一張圖），避免格子裡的文字被擷取器丟掉
- 網頁沒標編碼時自動偵測，避免中文亂碼
- 遇到網站驗證頁（「安全檢測」「Just a moment」）視為抓不到全文，改用 RSS 摘要
- 樣式不寫死顏色，跟著閱讀器的深色／淺色主題走
- 目錄最上面是 Gemini 挑的「今日重點」5 則，每篇標題下附一句話重點
- 評分是每 50 則一批，選文前會再把候選（最多 84 則）送一次 Gemini 做跨批去重，同一事件只留一則

## 失效來源自動停用

- 來源連續 3 天抓不到就停用，之後每 7 天重試一次，抓得到就自動恢復
- 狀態存在 Drive 的 `晨報/.state/feed-health.json`（含來源名稱，所以不放公開的 repo）；log 只印數量
- 想永久排除某個來源，用 `config.yaml` 的 `exclude_feeds`

## Gemini

1. 到 Google AI Studio（https://aistudio.google.com/apikey）建立 API key，放進 `secrets.env` 的 `GEMINI_API_KEY=`
2. `gemini.score_model`（評分）和 `summary_model`（摘要）各是一份模型清單，忙碌（503）時移到最後輪流試，下架（404）時移除；Google 換代時改這裡
3. 評分每 50 則送一次；摘要每 10 篇送一次，某批失敗只略過那 10 篇

## Google Drive（rclone）

- remote 名稱 `gdrive`，scope `drive.file`（只看得到 rclone 自己建立的檔案）
- 用自己的 OAuth client（Google Cloud 專案 `tw-stock-picker` 裡的「rclone」電腦版用戶端，發布狀態為正式版）
- 換 client 或重新授權後，要更新 GitHub Secret：
  ```
  gh secret set RCLONE_CONF -R marspaul/morning-digest < C:\Users\Maverick\AppData\Roaming\rclone\rclone.conf
  ```
- 因為 `drive.file` 的限制，換 client 之後舊 client 建的檔案看不到，Drive 會出現新的同名 `晨報` 資料夾

## 雲端執行（GitHub Actions）

- repo：https://github.com/marspaul/morning-digest （public，Actions 不扣 private 額度）
- Actions 的執行紀錄任何人都看得到，所以 workflow 設了 `DIGEST_PUBLIC_LOG=1`：log 只印數字，不印來源名稱和網址。改 log 時要守住這條
- Secrets：`GEMINI_API_KEY`、`FEEDLY_OPML`、`RCLONE_CONF`
  ```
  gh secret set GEMINI_API_KEY -R marspaul/morning-digest
  gh secret set FEEDLY_OPML -R marspaul/morning-digest < feedly.opml
  ```
  Feedly 訂閱有變就重新匯出 OPML 再跑第二行；Secret 上限 48 KB
- 手動跑：`gh workflow run digest.yml -R marspaul/morning-digest`
- 保活：public repo 60 天沒活動排程會被停用。workflow 每次會重新啟用排程，超過 50 天沒 commit 也會自動推空 commit；萬一還是被停用，GitHub 會寄信，到 Actions 頁面按 Enable 即可

## 本機同步到 Calibre

- Windows 工作排程器「晨報同步」，每天 09:10（電腦沒開就開機後補跑），執行 `sync.ps1`：
  1. 雲端沒有今天的 `digest-YYYYMMDD*.epub`（GitHub 排程漏跑），就 `gh workflow run` 補跑並等它跑完；已經有 run 在跑就直接等
  2. `rclone sync gdrive:晨報 D:\晨報 --exclude ".state/**"`
  - 紀錄寫在 `logs\sync.log`，腳本自己的訊息標 `[check]`
  - 排程動作：`powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File D:\claude\morning-digest\sync.ps1`
  - `sync.ps1` 要存成 UTF-8 with BOM（PowerShell 5.1 才讀得懂中文），而且使用者要有讀取權限，排程器才跑得動
- `D:\晨報\` 跟雲端保持一致，**不要放自己的檔案**，雲端沒有的會被刪掉
- 用 Calibre E-book viewer 直接開檔就好，不要用 Calibre 的「自動新增」監看這個資料夾：它匯入後會刪掉原檔

## 在 Windows 手動跑

```
run.bat                          正式跑（會上傳、記錄已讀）
run.bat --no-upload --keep-seen  測試用，可以一直重跑
run.bat --no-ai                  不呼叫 Gemini
```

## 備案：部署到 NAS（DS920+）

已改用 GitHub Actions，以下保留當備案。

1. 把整個目錄（不含 `.venv`、`out`、`logs`）複製到 `/volume1/docker/morning-digest`，`rclone.conf` 放到 `rclone/`
2. Container Manager → 專案 → 新增，用現有的 `docker-compose.yml`，建置映像
3. 任務排程表 → 使用者定義的指令碼（root），每天固定時間：
   ```
   cd /volume1/docker/morning-digest && docker compose run --rm digest
   ```
   （DSM 版本不同，指令可能是 `docker-compose`，先用 SSH 手動跑一次確認）
