# 公開文件索引

本目錄只收錄公開網站及 GitHub Pages 所需文件。非公開環境資料、設定與運作證據不在公開倉庫保存。

| 文件 | 用途 |
| --- | --- |
| [STATUS.md](STATUS.md) | 最新公開 workflow、Pages、freshness 及 live artifact 狀態 |
| [DECISIONS.md](DECISIONS.md) | 公開資料、測試、發布及隔離決策 |
| [AIRCON_COMPARE_GOVERNANCE.md](AIRCON_COMPARE_GOVERNANCE.md) | 公開機器治理規範 |
| [AIRCON_COMPARE_GOVERNANCE.zh-Hant.md](AIRCON_COMPARE_GOVERNANCE.zh-Hant.md) | 繁體書面語導讀 |
| [GOVERNANCE_MATRIX.md](GOVERNANCE_MATRIX.md) | 要求、gate 與證據矩陣 |
| [ADR](adr/) | 公開架構決策 |
| [architecture](architecture/) | 公開架構說明 |
| [文件同步 inventory](DOCS_SYNC_INVENTORY_20261026.json) | 2026-10-26 文件盤點 |

產品入口見 [README](../README.md)，更新歷史見 [CHANGELOG](../CHANGELOG.md)，公開需求見 [需求摘要](../需求摘要.md)，本輪交付證據見 [報告](../reports/DOCS_CHANGELOG_LINKS_20261026.zh-Hant.md)。

## 驗證

```bash
python scripts/check_docs_links.py --root .
python scripts/check_public_privacy.py --mode worktree
python scripts/run_acceptance.py --report /tmp/acceptance.json --log-dir /tmp/acceptance-logs
```

公開文件內的日期、筆數、build 與 run 只作所列發布的當次證據；現行狀態以 live metadata 及最新成功 Actions 為準。


## 2026-12-11 — 公開價格流程文件索引

查價資格見 [需求摘要](../需求摘要.md) 與 [決策紀錄](DECISIONS.md)，正式驗收見 [項目狀態](STATUS.md)，面向使用者的變更見 [README](../README.md)、[CHANGELOG](../CHANGELOG.md)及[公開網站的頁內更新日誌](https://calvinlau1012.github.io/aircon-compare/)。


### 2026-12-12 HKT · 查價月份與重複回報（候選）

查價記帳規則見 docs/DECISIONS.md 同日條目。驗收進度見 docs/STATUS.md。


### 2026-12-12 HKT · 整機報價核對（候選）

整機報價與舊快照覆核準則見同日 DECISIONS 及 STATUS。


### 2026-12-12 HKT · 用戶補充全新整機要求（候選）

正常列表只列明示全新、型號吻合的整機報價。排除配件、二手、翻新、陳列品、單售內外機、混合型號和狀態不明商品。沒有合資格報價時仍可按型號搜尋。 此要求取代同日低價門檻，適用所有金額及後備來源。舊價幅僅有最低一筆的商品證據，最多列該筆起價。官網快照獨立保留，歷史紀錄不改。


### 2026-12-12 HKT · 同型號多筆價格（候選）

同一型號逐筆核對全新整機報價。列表顯示合資格價幅，可展開查看每筆金額。舊資料只有最低價商品證據時，僅列已核實的起價。 報價筆數不代表獨立店舖數。篩選後沒有合資格報價，不以官網快照補入正常列表。搜尋結果中出現該型號但商品不符條件，不累計為停售證據。


### 2026-12-12 HKT · 限定自動查價搜尋條件（候選）

自動查價以「型號 全新 冷氣機」搜尋，逐筆排除配件及非新貨。搜尋不到合資格報價不代表停售。 只改自動搜尋詞，維持香港區、原型號識別、同一查詢次數及原有退避。無結果不另發寬鬆查詢。BigGo 為現役來源，PricesAPI 備用路徑共用查詢詞。搜尋詞是提示，最終逐筆驗證，沒有 AI 或人手審核步驟。

### 2026-12-12 HKT · 全新整機報價與首批接收（候選）

報價會逐筆核對幣別、新舊狀態及整機標題。單賣的遙控器、隔塵網和安裝服務不計入價幅，明確隨全新整機附送的遙控器或標準安裝則可保留。

跨月尚待首批結果時沿用上次已核實的快照和日期。接收收據缺失或與檔案不符時會顯示異常。

舊紀錄、原始報價及原始日期保留。只有收據與基準相符、尚待第一批的明確回應才可顯示等待。通訊失敗及一般 HTTP 409 不作此解讀。只接收時，以本輪執行識別、收據摘要、批次及四個檔案核對結果判定成功。只調整接收及價格判定，未更改排程或查詢次數。驗證見 tests/test_unit_quality.py、tests/test_unit_rollover.py 及公開端 tests/test_biggo_guard.py。
