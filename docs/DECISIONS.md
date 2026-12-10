# 公開決策紀錄

> 本檔只保留影響公開網站、公開資料及 GitHub Pages 的現行決策。完整內部運作歷史不屬公開倉庫。

## D-PUB-1 · 公開／非公開資料隔離

- 公開 repo 只保存公開網站所需的程式、資料、文件及公開驗收證據。
- 非公開環境的資料、設定、識別、hash、收據、路徑及運作證據不得加入公開 repo、網站、PDF 或 Actions artifact。
- 公開私隱 gate 必須在提交及發布前通過。

## D-PUB-2 · 動態資料與固定契約

- dataset date、登記／型號數、build、commit、workflow run、取得／套用時間、stage／status 及最新日誌日期，必須由 metadata、收據或報告內容動態取得。
- 隔離單元 fixture 可使用固定 sentinel，但不得拿來判斷 live candidate。
- `00:30 HKT` 排程、72 小時 freshness、介面尺寸上限、hash／收據 fail-closed 及每個公開 artifact 的 source pin 屬契約，可固定；source pin 必須隨新 release 精確更新。

## D-PUB-3 · 原子發布與 fail-closed

- HTML、PDF、CSV 與 metadata 必須視為同一發布單位，hash 及來源互相綁定。
- 候選在 commit 前須於隔離 clean snapshot 跑完整 gates。
- push、來源綁定、artifact 建置、Pages deploy 或部署後驗證任何一步失敗，均不得把部分產物視為成功。
- 程式或報告來源改變時必須重建 HTML／PDF／metadata，不沿用不相容舊產物。

## D-PUB-4 · Chrome 驗收

- GitHub Daily、Pages 及 GATE-08 的正式瀏覽器契約使用 Chromium。
- 缺字型或 browser library 屬驗收環境問題，應修復環境；不得改用另一引擎冒充 Chrome 通過。
- 搜尋、篩選、排序、比較、Escape、focus、手機／桌面、深淺色、console 及 failed request 都屬發布後檢查範圍。

## D-PUB-5 · 來源時間與待補資料

- EMSD、品牌官網、價格快照及發布時間分開記錄，不互相補造。
- 官網確實沒有可驗證資料時保持正常待補；抓取、TLS、parser、收據、hash 或部署錯誤仍須 fail closed。
- 價格原始取得時間沒有可信證據時保持 unknown。

## D-PUB-6 · 2026-10-27 發布閉環

- PR #34 merge `dcc602c`。
- 自動重建 `40420036460` 成功，artifact commit `b1fcb68`。
- Pages `40421702984` 的 build、deploy、GATE-08 成功。
- Freshness `40488083837` 判定 fresh。
- 公開文件後續更新繼續遵守 D-PUB-1 至 D-PUB-5。

## D-PUB-7 · 2026-10-31 取得時間的一致取樣

- `gmtime()` 的隱含取時與明確 `time.time()` 取樣在秒交界可不同步；取得時間及批次窗口統一由 `biggo_acquisition.utc_stamp()` 格式化明確取樣。
- 測試固定的是隔離時鐘，正式時間仍從實際回應完成時取得；不以收據發布、套用或網站發布時間代替。
- 秒、日、月、年邊界都須可重現；真正早於窗口或超出既定容差的結果仍拒絕。


## 2026-11-03 · EMSD 官方 CSV 作正式來源

每日流程使用 DATA.GOV.HK 目錄解析的 EMSD 官方 CSV；分頁網頁只保留診斷用途，不再是發布前提。本決策取代早前雙來源必須相等的規則，歷史收據仍按原契約驗證。來源網址、TLS、欄位、供應狀態、唯一登記、必填規格、原始 bytes 與產物 hash 繼續驗證；不合格不發布。

筆數取實際 CSV，不設歷史 1,700 筆下限。相對上一份可信 CSV，單次撤銷超過 20% 登記則阻擋待核（包括同筆數但大批身份被替換），正常增長及小幅撤銷可通過。此比例是明示的異常保護政策，並非官方產品總數。新收據標記 csv-only；相容 raw 收據中的 page/chunk 單位是 CSV 檔案，不代表抓取網頁。取得時間使用 HTTP 完成時間。

人工 receive_only 選項只接收已完成共享價格結果，不發起 BigGo 請求；正常00:30 HKT排程及既定價格業務政策保持。

### 2026-12-10 HKT · 單向接收候選

私人端優先，公開端保留直接查價。兩端使用同一帳戶，分開冷卻並記錄認證及搜尋請求。公開端可接收已驗證價格鏈，私人端只接受用量及批次控制資訊。官方限額與重置週期未知。此為本機候選，啟用前須核對正式分支、來源版本、兩端排程及復原流程。

### 2026-12-10 HKT · 價格鏈遷移起點（維護者確認）

沿用私人端已核實的 12 月價格快照及終批收據，保留舊批次、用量及操作紀錄。2027 年 1 月在新協調儲存開鏈，按原有需求及來源版本檢查啟動。公開端直接查價接入須先完成隔離驗收，正式切換另待維護者確認。
