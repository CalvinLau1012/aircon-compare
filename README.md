# ❄️ 香港空調對比報告

香港窗口式及分體式空調的公開資料整理、篩選與比較網站。

- 公開網站：<https://calvinlau1012.github.io/aircon-compare/>
- HTML：[`index.html`](index.html)
- PDF：[`空調對比報告.pdf`](空調對比報告.pdf)
- CSV：[`emsd_空調能源標籤.csv`](emsd_空調能源標籤.csv)
- Metadata：[`metadata.json`](metadata.json)

## 最新公開狀態

2026-10-27 當次證據：v1.2.9、build `B20261026.197.1`、1,782 筆 EMSD 登記、1,721 個型號。自動重建 run `40420036460`、Pages run `40421702984` 與 freshness run `40488083837` 均成功；四檔與指定 artifact commit `b1fcb68` 逐 byte 相同，Chromium GATE-08 通過。

時間敏感數值只代表該次正式發布。網站會從 metadata 顯示現行資料日期、版本及來源狀態，不以 README 的歷史數字取代 live 狀態。

## 資料與時間語義

- EMSD 欄位以香港機電工程署公開資料為基礎。
- 品牌官網資料只在有可驗證來源時補充；確實未刊登的欄位保持待補，不猜測。
- 價格是分批快照；沒有可信原始取得時間時明確顯示「未確認」，不以套用或部署時間補造。
- 每日 `00:30 HKT` 是預定觸發時間，不是資料日期，也不保證平台準時開始。

## 動態與固定值

- 必須動態：dataset date、登記／型號數、build、commit、run ID、來源時間、stage／status 及最新日誌日期。
- 可以固定：隔離單元 fixture 的 sentinel、72 小時 freshness 門檻、介面尺寸上限、hash／收據 fail-closed 規則，以及每個公開 artifact 的精確 source pin。

## 公開／非公開隔離

公開倉庫只保存公開網站所需的程式、資料、文件與驗收證據。非公開環境的資料、設定、識別、hash、收據、路徑及運作證據不會收錄。

## 文件

- [文件索引](docs/README.md)
- [公開狀態](docs/STATUS.md)
- [公開決策](docs/DECISIONS.md)
- [更新紀錄](CHANGELOG.md)
- [公開需求摘要](需求摘要.md)
- [文件／連結交付報告](reports/DOCS_CHANGELOG_LINKS_20261026.zh-Hant.md)

## 本機驗證

```bash
python scripts/check_docs_links.py --root .
python scripts/check_public_privacy.py --mode worktree
python scripts/run_acceptance.py --report /tmp/acceptance.json --log-dir /tmp/acceptance-logs
```

正式發布仍須由 GitHub Actions 重建產物、通過 Pages build／deploy／GATE-08，並核對線上四檔。


## 2026-11-03 · EMSD 官方 CSV 作正式來源

每日流程使用 DATA.GOV.HK 目錄解析的 EMSD 官方 CSV；分頁網頁只保留診斷用途，不再是發布前提。本決策取代早前雙來源必須相等的規則，歷史收據仍按原契約驗證。來源網址、TLS、欄位、供應狀態、唯一登記、必填規格、原始 bytes 與產物 hash 繼續驗證；不合格不發布。

筆數取實際 CSV，不設歷史 1,700 筆下限。相對上一份可信 CSV，單次撤銷超過 20% 登記則阻擋待核（包括同筆數但大批身份被替換），正常增長及小幅撤銷可通過。此比例是明示的異常保護政策，並非官方產品總數。新收據標記 csv-only；相容 raw 收據中的 page/chunk 單位是 CSV 檔案，不代表抓取網頁。取得時間使用 HTTP 完成時間。

人工 receive_only 選項只接收已完成共享價格結果，不發起 BigGo 請求；正常00:30 HKT排程及既定價格業務政策保持。


## 2026-12-11 — 公開價格更新流程切換

公開站已接入直接查價後備流程，沿用 12 月已核實的價格快照。香港時間每月 2 日 01:00 起，若當月尚未有優先批次，公開站才可依需求直接查價。每日流程按實際執行時間判斷資格。切換驗收使用接收模式，BigGo 認證及搜尋均為零。現行網站與 PDF 分別由正式發布流程生成，同一快照的身份見網站中繼資料。


### 2026-12-12 HKT · 查價月份與重複回報（候選）

查價記帳預設採香港月份。相同執行的回報有差異時，查閱 batch_report_conflicts 及原 batch_reports，毋須重跑查價。明訂窗口、查價資格及冷卻政策維持原有設定。

- 2026-12-12 資料審查補充：原抓取入口接納 2.5 級，發布驗證才會拒絕。候選在寫入 CSV 前驗證製冷及供暖級別，保留無供暖標記；報價排除布林值及溢位。


### 2026-12-12 HKT · 公開端封存月份接收修正（候選）

私人服務明確回報 migration-hold 時，公開端核對已完成第七批的原共享協調器與本地資料，通過後由標準接收器重驗收據。缺資料、月份或雜湊不符不得改判成功。獨立重查不作正式基準。
