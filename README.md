# 合唱曲目資料規格 v0

**交換一首曲子，預設交一個[單曲資料包](v0/docs/package.md)（`.thaulian`）。** 有原稿就交[原稿與譜](v0/examples/authoring.thaulian)，接收端再展開聲線、演唱指示與練習編排。沒有原稿才交[固定聲線](v0/examples/round.thaulian)。

收到 `.thaulian` 時，先看 `manifest.json` 的 `format`。單曲資料包的識別字是 `thaulian.package/v0.8`。另外分享錄音的[演奏包](v0/docs/performance-package.md)也用這個副檔名。

**目前是 v0，仍可能有不相容的修改。** 所有範例都是虛構的，沒有附音檔。

這份規格以人聲為主。鋼琴可以提供音檔。有權分享樂譜時，可以附上 PDF，也可以[交接 MusicXML 譜檔和編訂稿](v0/docs/package.md#交接編訂來源實驗性)，供接手者重算聲線、核對器樂音符。器樂力度、踏板等記號仍須回到原譜處理。

## 從哪裡開始

[依用途找文件、結構檔與範例](v0/README.md)

- **想讓播放器顯示歌詞、分部練唱或背譜**：從[做出第一首練唱成品](v0/docs/start.md)開始。
- **想寫播放器**：讀[練唱成品](v0/docs/practice.md)和[播放器行為](v0/docs/player.md)。
- **想交換已展開的可編輯人聲聲線**：讀[聲線](v0/docs/vocal-lines.md)。連同樂譜或錄音一起交付時，用[單曲資料包](v0/docs/package.md)。
- **想從譜開始一起編訂**：把分工、唱法與練習寫在[曲目編訂稿](v0/docs/authoring.md)，把稿和譜放進[單曲資料包](v0/docs/package.md#交接編訂來源實驗性)。
- **想接手別人的曲目，或想知道還缺什麼**：讀[交接曲目時需要哪些資料](v0/docs/workflow.md)。v0 還不能交換從原譜重建所需的全部資料。
- **想另外分享錄音**：用[演奏包](v0/docs/performance-package.md)，接收者沿用已有的單曲資料包。

## 交換格式

| 格式 | 內容 | 識別字 | 檢查 |
| --- | --- | --- | --- |
| [單曲資料包](v0/docs/package.md) | 原稿與譜，或固定聲線。可附錄音與對時 | 清冊的 `thaulian.package/v0.8` | `package.py check` |
| [曲目編訂稿](v0/docs/authoring.md)（實驗性） | 原譜分工、唱法與練習，可分別展開 | `thaulian.authoring/v0.7` | `authoring.py` 配原譜 |
| [練唱成品](v0/docs/practice.md) | 播放器需要的歌詞、時間與音軌 | `practice.format` 為 `thaulian.practice/v0.2` | `check_practice.py` |
| [聲線](v0/docs/vocal-lines.md) | 展開反覆後，每人唱的音與詞 | `thaulian.vocal-lines/v0.1` | `validate.py` |
| [演唱指示](v0/docs/directions.md) | 速度、拍長、同音接法、字尾、記號唱法、收音、下滑與人聲力度 | `thaulian.directions/v0.5` | `package.py check` |
| [練習編排](v0/docs/practice-guide.md) | 分句、譯文、切換提示與題目 | `thaulian.practice-guide/v0.3` | `package.py check` |
| [演奏包](v0/docs/performance-package.md) | 另交一份或多份錄音與對時 | 清冊的 `thaulian.performance-package/v0.2` | `package.py check` 加 `--score` |
| [演奏對時](v0/docs/performances.md) | 譜與實際錄音的對應，可跳段或重唱 | `thaulian.performances/v0` | `package.py check` |

聲線與練唱成品都有名為 `practice` 的欄位，內容不同：前者是譜面段落的陣列，後者是播放資料的物件。

## 製作時的輔助檔

直接從原稿和譜取得音、詞、器樂和來源位置，請用 [Python 讀譜程式庫](v0/docs/authoring.md#在程式裡讀原稿)。下表列出特定工作會用到的輔助檔。可用 `check_authoring.py`。

| 檔案 | 識別字 |
| --- | --- |
| [曲名與語言檔](v0/docs/supplementary.md#曲名與語言檔) | `thaulian.song/v0` |
| [路線名稱檔](v0/docs/supplementary.md#路線名稱檔) | `thaulian.route-names/v0` |
| [分組預設檔](v0/docs/supplementary.md#分組預設檔) | `thaulian.route-defaults/v0` |
| [替代唱法](v0/docs/routes.md)（實驗性） | `thaulian.routes/v0.1` |

## 怎樣才算符合規格

1. JSON 檔案使用不含 BOM 的 UTF-8，沒有重複的鍵。
2. 符合該格式的 JSON Schema（Draft 2020-12）。沒有列出的欄位一律不接受。
3. 符合該格式的跨欄位與跨檔案規則。資料包另須核對檔案清單、摘要與內容。

程式檢查資料是否自相一致。音符、歌詞、分部是否忠於原譜，仍須對照樂譜及適用指示。練唱成品裡的[核對狀態](v0/docs/practice.md#來源與核對)另有規定。

識別字要完整比對，不從檔名或欄位推測格式。JSON Schema 的 `$id` 只用來識別與互相引用，不是可下載的網址。

### JSON 摘要怎麼算

新版單曲包 v0.5、v0.6、v0.7、v0.8 和演奏包 v0.2 的每份 JSON（含清冊）都必須符合 RFC 8785（JCS）。手寫原稿可保留縮排，打包工具負責正規化。接收端必須拒絕非正規的成員，即使摘要相符。

- **JSON**　以正規化後的 UTF-8 位元組計算 SHA-256，無 BOM、結尾換行或多餘空白。清冊 `files` 直接核對解壓後的位元組。[演奏包](v0/docs/performance-package.md#檢查與配對)的聲線及[校訂紀錄](v0/docs/authoring.md#校訂依據)的摘要也用這套算法。物件鍵依 UTF-16 碼元排序，陣列維持順序，字串不做 Unicode 正規化。拒絕重複鍵、無效 Unicode、非有限值、絕對值大於 9007199254740991 的數值及捨入成整數的非整數。
- **MusicXML、PDF 和音檔**　保留原始位元組，直接計算 SHA-256。

### 整數怎麼寫

整數看數值。刻度寫成 `8`、`8.0` 或 `8e0` 都是整數，`8.0000000000000001` 則有小數部分。音訊的秒數另依各格式的[時間規則](v0/docs/timing.md#秒數的比較)比較。

- **獨立 JSON**　數值範圍依各欄位規定。為了讓不同工具都能精確讀取，建議整數直接寫成 `8`，絕對值不超過 2⁵³ − 1。直接用雙精度浮點數讀取的工具可能分不出相鄰的大整數，也可能漏掉很小的小數部分。
- **交換包與正規化摘要**　單曲包 v0.5、v0.6、v0.7、v0.8 和演奏包 v0.2 內的每份 JSON，所有數值的絕對值都**不得超過 2⁵³ − 1**（9007199254740991）。依上述規則計算聲線或校對摘要時，即使文件尚未打包，也適用這項限制。例如 `8.0` 打包後寫成 `8`，`9007199254740992` 則必須拒絕。

### 如何選用同一版規格

**每種檔案各自標出讀法。** 例如一份 `thaulian.package/v0.8` 單曲資料包，可以含主譜與 `thaulian.authoring/v0.7` 曲目編訂稿。讀包時先查清冊，再逐一查檔案的格式識別字。每個都支援，還要核對彼此的關係。

- **讀檔**　新建時使用上表格式。另可讀取單曲包 v0.7（含原稿 v0.4 至 v0.6）、v0.6（含原稿 v0.4 或 v0.5）、v0.5（含原稿 v0.4）、v0.4（含原稿 v0.3）及演奏包 v0、v0.1，依原版規則核對。
- **改規格**　只要規則讓任何檔案從合法變成不合法、反過來，或使原有資料的意思改變，就給該格式新號碼。新增可省略的欄位也算。引用它的格式若跟著改變，也要各自換號。
- **編號**　採用新規則時，從 `v0.1` 起依序遞增。`v0.9` 之後是 `v0.10`。已分配的號碼只能代表原來的讀法。試驗期間以整份快照辨識草稿。
- **重現**　修正文字、補例子或讓工具符合原有規則，不改檔內識別字。需要指出確切的文件、測例和程式時，請提供可取得的 Git 提交或完整快照與摘要。

遇到未定義的欄位或列舉範圍以外的值，請拒絕該份資料。保留原件，不要刪掉看不懂的部分再當作通過。聲線用 [`other`](v0/docs/vocal-lines.md#延音線與音頭記號) 保存的記號符合既有結構，即使工具還不知道怎麼唱也可以保留。

**格式檢查與製作能力分開判定。** 一份稿可以用 `it` 標示義大利文。能讀這份稿的程式未必能合成義大利文人聲。製作工具可只支援部分語言、記號、分工或它們的組合。無法製作時，請保留原件，說明在哪一步、哪個位置缺少什麼能力。換用支援該需求的工具時，原稿可以沿用，成品可能不同。

## 執行檢查

用其他語言實作時，可以直接使用[跨語言測例](v0/docs/conformance.md)核對聲線和練唱成品。

需要 Python 3.11 以上與 jsonschema 4.18 以上，不需要網路。參考程式只示範規則，其他工具可用任何語言撰寫。

在 `v0/` 目錄檢查單一檔案：

```sh
python3 -B tools/check_practice.py examples/first-song.json
```

在 `v0/` 執行全部測試：

```sh
python3 -I -B tests/run.py
```

欄位表由結構檔產生。修改結構檔後，在 `v0/` 目錄更新文件：

```sh
python3 -B tools/reference.py write docs/*.md
```

## 授權

本目錄的文件、結構檔、範例與程式以 CC0 1.0 釋出，全文見 `LICENSE`。可以自由使用、修改和散布，不必註明出處。用這些格式製作的曲目，其樂譜、歌詞與錄音的權利不受影響。
