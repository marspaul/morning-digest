# 晨報 morning-digest

每天早上抓 RSS，用 Gemini 依興趣挑文章，產生含全文和灰階圖片的 EPUB，給電子紙閱讀器看。

流程：抓 RSS → Gemini 打分數（沒 key 就用關鍵字）→ 挑前 30 則 → 抓全文與圖片 → Gemini 寫中文標題與摘要 → EPUB → 複製／上傳

## 檔案

| 檔案 | 用途 |
|---|---|
| `config.yaml` | 興趣、來源、篩選數量、圖片大小、上傳位置 |
| `feedly.opml` | Feedly 匯出的訂閱（自己放，會和 config 裡的來源合併） |
| `secrets.env` | Gemini API key（從 `secrets.env.example` 複製） |
| `out/` | 產生的 `digest-YYYYMMDD.epub`，保留 14 天 |
| `state/seen.json` | 已處理過的網址，避免隔天重複 |
| `logs/` | 每天的執行紀錄 |

## 在 Windows 跑

```
run.bat                          正式跑（會上傳、記錄已讀）
run.bat --no-upload --keep-seen  測試用，可以一直重跑
run.bat --no-ai                  不呼叫 Gemini
```

## Gemini API key

1. 到 Google AI Studio（https://aistudio.google.com/apikey）用 Google 帳號建立 API key
2. 複製 `secrets.env.example` 成 `secrets.env`，填入 `GEMINI_API_KEY=...`
3. 免費額度在 AI Studio 看；訂閱多的話一天約 10 次（每 50 則評分一次，加上摘要一次）
4. 模型在 `config.yaml` 的 `gemini.score_model`（評分）和 `summary_model`（摘要），各自是清單，忙碌或下架會自動換下一個；Google 換代時改這裡

## Feedly 訂閱

網頁版登入後開 https://feedly.com/i/opml 下載，改名成 `feedly.opml` 放在這個目錄。Feedly 的資料夾名稱會當成分類提示，實際分類由 Gemini 決定。

## 上傳

`config.yaml` 的 `upload`：

- `local_dirs`：直接複製到資料夾，例如 Dropbox 或 Google Drive 電腦版的同步資料夾
- `rclone_remotes`：用 rclone 上傳，例如 `gdrive:晨報`

rclone 的 Google Drive 授權要開瀏覽器，建議在 Windows 上做：

1. 安裝 rclone，執行 `rclone config`，新增名為 `gdrive` 的 Google Drive remote
2. 把 `%APPDATA%\rclone\rclone.conf` 複製到 NAS 的 `morning-digest/rclone/rclone.conf`

## 部署到 NAS（DS920+）

1. 把整個目錄（不含 `.venv`、`out`、`logs`）複製到 `/volume1/docker/morning-digest`
2. Container Manager → 專案 → 新增，路徑選上面目錄，用現有的 `docker-compose.yml`，建置映像
3. 控制台 → 任務排程表 → 新增 → 排程的任務 → 使用者定義的指令碼，使用者 root，每天 07:15：
   ```
   cd /volume1/docker/morning-digest && docker compose run --rm digest
   ```
   （DSM 版本不同，指令可能是 `docker-compose`，先用 SSH 手動跑一次確認）
4. 控制台 → 硬體與電源 → 電源排程：每天 07:00 開機、08:30 關機
5. Threads 要靠 RSSHub，另外架好後在 `config.yaml` 的 `feeds` 加 `http://NAS:1200/threads/帳號`

## 雲端執行（GitHub Actions）

`.github/workflows/digest.yml` 每天台灣時間 06:20 自動跑（GitHub 排程尖峰可能延遲 10～30 分鐘），產生後上傳到 Google Drive 的 `晨報/`，超過 14 天的自動刪除。

- repo 是 public，Actions 的執行紀錄任何人都看得到，所以 workflow 設了 `DIGEST_PUBLIC_LOG=1`：log 只印數字，不印來源名稱和網址
- Feedly 清單、Gemini key、rclone 設定只放 Secrets：

  ```
  gh secret set GEMINI_API_KEY -R marspaul/morning-digest
  gh secret set FEEDLY_OPML -R marspaul/morning-digest < feedly.opml
  gh secret set RCLONE_CONF -R marspaul/morning-digest < %APPDATA%\rclone\rclone.conf
  ```

  Feedly 訂閱有變就重新匯出 OPML 再跑第二行；Secret 上限 48 KB
- 已讀紀錄存在 Drive 的 `晨報/.state/seen.json`，本機和雲端共用
- 手動跑：`gh workflow run digest.yml -R marspaul/morning-digest`
- 保活：public repo 60 天沒活動排程會被停用。workflow 每次會重新啟用排程，超過 50 天沒 commit 也會自動推空 commit；萬一還是被停用，GitHub 會寄信，到 Actions 頁面按 Enable 即可
