# 演奏包 v0.2

團員已有[單曲資料包](package.md)時，每次團練都可以另發一個演奏包，只交錄音和[演奏對時](performances.md)。同一份曲目可配零至多個演奏包，曲目不必列出演奏包，也不用重新打包。多次演奏若要一起分享，可以放在同一包的 `versions`。

分享前請確認錄音中每個人的意願與分享權限。即使沒有附譜，聲音、檔名或演奏名稱仍可能讓人認出演唱者。

## 內容與識別

兩種包都是副檔名為 `.thaulian` 的 ZIP。先讀 `manifest.json` 的 `format`，不支援就拒絕。演奏包只放以下三類檔案。

| 路徑 | 內容 |
| --- | --- |
| `manifest.json` | [演奏包清冊](#清冊欄位) |
| `performances.json` | 一份或多份演奏，與內附時共用相同格式 |
| `assets/` 下的音檔 | 本包演奏所引用的所有錄音，不能夾帶未引用的檔案 |

同一包修訂對時、修正錄音或重新核對新版聲線時沿用演奏包的 `id`。另發一次演奏用新的包代號。包內各次演奏的代號只在該包內有意義。不同包裡同名的音檔、音源組與演奏互不覆蓋。以包代號和包內的演奏代號一起識別一次演奏。所有包共用一套代號，不同包不得同號。

## 檢查與配對

| 編號 | 要求 |
| --- | --- |
| K4 | 套用單曲資料包的 [K1、K2](package.md#檢查規則)，根層檔案改用上表清單，附件只收音檔。清冊符合[結構檔](../schemas/performance-package.schema.json)，`id` 不得等於 `scoreId` |
| K5 | 按[演奏對時規則](performances.md#檢查規則)檢查本包的結構、時間、音檔與聲道。只准引用本包的音檔，且每個音檔都須被引用 |
| K6 | 配對的單曲資料包須通過 [單曲包全部檢查](package.md#檢查規則)，含該版本適用的 K3a、K3b，清冊的 `id` 等於 `scoreId`，聲線摘要等於 `vocalLinesSha256`。用該聲線完成 E2a 的刻度上限與 E2c 的路線檢查 |

只通過 K4、K5 時標示為未配對。完整通過 K6 後才能按譜使用。不得憑曲名或檔名配對，也不從清冊指定的外部位置下載檔案。

清冊與對時檔都遵守[JSON 摘要規則](../../README.md#json-摘要怎麼算)。舊版 v0.1 和 v0 可有縮排，清冊照原始檔案核對。

**v0.2 和 v0.1 依聲線內容配對。** 有原稿時依[標準表示](authoring.md#從編訂稿展開聲線時的標準表示)展開預設唱法，無原稿時讀取包內的 `vocal-lines.json`。驗證後將完整聲線依 RFC 8785（JSON Canonicalization Scheme） 正規化，取 UTF-8 位元組的 SHA-256，不加 BOM 或結尾換行。接收端可以直接從記憶體計算，不必寫出檔案。清冊 `files` 仍逐檔核對原始位元組。

重新縮排、交換物件欄位順序、換用等值的 JSON 跳脫或數字寫法都不影響配對。物件鍵依 UTF-16 碼元排序，陣列保留順序，字串不做 Unicode 正規化。數值採有限的 binary64，絕對值上限為 9007199254740991。非整數若捨入成整數，須拒絕配對。遇到重複鍵、無效 Unicode 或無法正規化的資料也須停止，不能改試原始位元組摘要。

**讀取舊版 v0。** 格式識別字為 `thaulian.performance-package/v0` 時，沿用相同清冊結構。聲線摘要改依舊規則核對原始位元組。舊單曲包 v0.4 有原稿時使用參考工具 `authoring.py --emit vocal-lines` 的 UTF-8 輸出，含結尾換行。單曲包 v0.5 至 v0.8 有原稿時使用正規化的展開結果。無原稿時使用包內聲線解壓後的位元組。即使只改縮排，舊包也無法直接沿用。新建演奏包一律用 v0.2。

只換 PDF 或改曲名不影響配對。若更動音高、節奏或讀音，請找回相符的曲目版本，或重新核對錄音與新版聲線的路線、刻度及對時，必要時修正後重發演奏包。不得只替換摘要。摘要不能證明錄音確實唱了這份譜。即使只改指定速度或鋼琴譜，聲線摘要都可能相同。這時仍要核對錄音中的速度和鋼琴，才能判斷是否符合新版。

錄音可能跳段、重唱或有空白。同一譜位可對到多個時間。即使配對成功，也不能直接當成[練唱成品](practice.md)的固定時間軸或背譜題目切點。

## 清冊欄位

<!-- fields: ../schemas/performance-package.schema.json -->
### 演奏包清冊

| 欄位 | 型別 | 必填 | 說明 |
| --- | --- | --- | --- |
| `format` | `"thaulian.performance-package/v0.2"` | 是 | 演奏包的格式識別字。 |
| `id` | 字串 | 是 | 這份演奏包的 UUID，以小寫標準格式表示。修訂同一包時沿用。 |
| `title` | 字串 | 是 | 演奏包名稱。 |
| `scoreId` | 字串 | 是 | 所用單曲資料包的編曲 UUID。 |
| `vocalLinesSha256` | 字串 | 是 | 聲線 JSON 依 RFC 8785 正規化後的 SHA-256 摘要，以小寫十六進位表示。 |
| `files` | 名稱 → 字串 | 是 | 以清冊以外的每個檔案在包內的完整路徑為鍵，值為解壓後原始位元組的 SHA-256 摘要，以小寫十六進位表示。 |
<!-- /fields -->

## 參考工具

已有 `song.thaulian`、`performances.json` 及其中唯一引用的 `room.wav` 時，在 `v0/` 執行以下指令。製作工具從單曲資料包取得配對資料，無須手抄摘要。

```sh
python3 -B tools/package.py pack-performances song.thaulian performances.json recording.thaulian --title '團練' --id 374db7fe-902a-41e9-a42d-97fc57bdb457 --asset room.wav
python3 -B tools/package.py inspect recording.thaulian
python3 -B tools/package.py check recording.thaulian --score song.thaulian
python3 -B tools/package.py install song.thaulian library
python3 -B tools/package.py install recording.thaulian library
python3 -B tools/package.py recordings library
```

`inspect` 只查包內內容，演奏包顯示 `unpaired`。`check` 必須提供相符的單曲資料包才會回報 `paired`。安裝時先裝曲目，演奏包只與已安裝的曲目配對。不同種類的包同號時，即使指定取代也會拒絕安裝。更新同一包須明寫 `--replace`，不可改指另一份編曲。

`list` 仍只列曲目。`recordings` 重新核對所有獨立演奏包，列出已配對的 `paired`、缺曲目的 `missing` 和聲線已改的 `mismatch`。兩種清單都將損壞或無法核對的檔案列為 `invalid` 並附原因，其他包繼續檢查。舊包損壞或無法驗讀時，工具保留原件。要另行安裝，請看[本機曲庫](package.md#本機曲庫)。

更換曲目時不刪除先前的獨立演奏包。曲庫內同一代號只留一版，若要換回舊版，請在取代前另存舊包。無論哪一包被替換，即使代號不變，也須重新配對，不能沿用舊的檢查結果或對時。換回舊曲目後，舊演奏包可重新通過配對，新版專用的包則改列為不符。

## 聲線換版時另存演奏包

已有聲線 v0 的單曲包及當時配對的演奏包，現在只有聲線格式升至 v0.1，可用 Python 參考工具另存一份演奏包。

```sh
python3 v0/tools/package.py upgrade-performances 舊曲.thaulian 新曲.thaulian 舊演奏.thaulian 新演奏.thaulian
```

工具先驗證兩份曲目和原配對。曲目識別、文件集合、音樂內容和附件須相同。若以原稿交付，支援 v0.5 至 v0.7 之間的升版。允許聲線與演唱指示的版本識別隨之更新，原稿的聲線校對摘要各自保留，不轉授校對。原譜、選法、力度或速度有變化都拒絕。只有固定聲線時只能核對包內實際提供的資料，無法證明未提供的樂譜或演唱指示沒有改變。

輸出保留演奏包識別與音檔，依新版重新驗證對時和聲線配對。指定的輸出檔須不存在。舊包仍與原曲配對，原件不會被覆寫。此命令不會安裝或上傳資料。

在檔名改為 `vocal-lines.json` 之前製作的試行包，須在同一命令加上 `--early-lines`。只接受單曲包 v0、v0.1、v0.2 僅含 `lines.json`（`thaulian.lines/v0`），配上以 `linesSha256` 綁定其原始位元組的 v0 演奏包。先核對舊摘要、識別與對時，再將聲線欄位 `lines` 改讀為 `vocalLines`，套用上面的換版限制。兩種摘要欄同時出現、混用新舊檔名或有額外資料均拒絕。一般讀取不會自動猜測舊格式。
