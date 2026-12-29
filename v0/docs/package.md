# 單曲資料包 v0.8

包內全部 JSON（含清冊）遵守[JSON 摘要規則](../../README.md#json-摘要怎麼算)。先核對原始成員摘要，再檢查是否已正規化。單曲包 v0.8 可保存編訂稿 v0.4 至 v0.7，也可用獨立聲線 v0 或 v0.1，演唱指示 v0.3 至 v0.5。舊包 v0.7 至多接收編訂稿 v0.6、指示 v0.4，聲線版本範圍相同。舊包 v0.4 至 v0.6 僅收聲線 v0 和指示 v0.3。單曲包 v0.6 使用編訂稿 v0.5，也可原樣保存 v0.4 稿。單曲包 v0.5 的編訂稿限 v0.4，仍逐一核對正規化 JSON。讀取舊包 v0.4 時，只接受編訂稿 v0.3 或固定聲線，按原始位元組驗清冊，允許 JSON 有縮排。既有包不會被改寫。

把一首曲子交給另一個工具時，用一個副檔名為 `.thaulian` 的 ZIP 檔。**有原稿就交原稿和譜。沒有原稿才交固定聲線。** 工具在讀取時產生其餘可重算的資料。

| 要交接什麼 | 請準備 | 工具負責 |
| --- | --- | --- |
| 已選定的唱法 | 聲線。可附演唱指示、練習編排、對時與附件 | 核對每個檔案及相互關係 |
| 可繼續修改的分工和唱法 | 一份 `authoring.json`、主譜和用到的器樂另譜 | 核對全部選法，展開預設聲線、指示與編排 |

兩種交接都用編曲代號識別同一份編曲。兩份範例都用 v0.8。打開 ZIP 可以看到兩種交接方式的差別。

| 範例 | 包內檔案 | 接手者能做什麼 |
| --- | --- | --- |
| [風與雲](../examples/authoring.thaulian) | `manifest.json`、`authoring.json`、`score.musicxml` | 繼續改分工和讀音，重新產生聲線 |
| [回聲](../examples/round.thaulian) | `manifest.json`、`vocal-lines.json` | 直接取得選定唱法的音和詞 |

要一次交出整首就內附錄音。之後新增錄音或分開分享，請用[演奏包](performance-package.md)。兩者都用 `.thaulian`，先讀清冊的 `format` 決定包的種類，遇到未知格式就拒絕。

## 內容

清冊的版本只識別包的規則。包內每個檔案仍須分別核對格式識別字，讀者不支援任何一項就拒收整包。

| 成員 | 必填 | 內容 |
| --- | --- | --- |
| `manifest.json` | 是 | 清冊列出編曲的識別碼、曲名，以及其他每個檔案的摘要 |
| `vocal-lines.json` | 僅在無稿時必填 | [聲線](vocal-lines.md) |
| `authoring.json` | 繼續編訂時附上 | [曲目編訂稿](authoring.md)，須連同主譜交付 |
| `score.musicxml` | 有原稿時必填 | 編訂時使用的未壓縮 MusicXML 主譜（實驗性） |
| `scores/<sha256>.musicxml` | 有另譜時必填 | [器樂另用的譜](authoring.md#器樂另用一份譜)，檔名取自該譜的原始位元組摘要（實驗性） |
| `directions.json` | 僅無稿時可附 | [演唱指示](directions.md) |
| `practice-guide.json` | 僅無稿時可附 | [練習編排](practice-guide.md) |
| `performances.json` | 否 | [演奏對時](performances.md) |
| `assets/` 下的 PDF 或音檔 | 否 | 樂譜與錄音 |

例如含樂譜與錄音的資料包可有以下五個檔案。清冊使用完整路徑 `assets/room.wav`，演奏對時的 `file` 只寫 `room.wav`。

```text
manifest.json
vocal-lines.json
performances.json
assets/score.pdf
assets/room.wav
```

同一份編曲修訂後沿用同一個 `id`，不同編曲用不同的 `id`。檔名不代表聲部或播放次序。

摘要只能發現檔案損壞或內容不符，不能證明是誰製作的，也不代表有散布的授權。附件都是選配，只放有權分享的檔案。有私人註記的樂譜不必附上。

## 檢查規則

| 編號 | 要求 |
| --- | --- |
| K1 | ZIP 只放上表指定的檔案。器樂另譜只放在 `scores/` 下一層，附件只放在 `assets/` 下一層。完整路徑不重複，只用一般檔案，不得有目錄項目、連結或加密，壓縮方式限 Store 或 Deflate |
| K2 | 成員與清冊列出的檔案完全相同，每個檔案的 SHA-256 與清冊相符 |
| K3 | `manifest.json`、`vocal-lines.json`、選填的 `directions.json`、`practice-guide.json` 和 `performances.json` 各自符合該格式的規則 |
| K3a | `authoring.json` 和 `score.musicxml` 一起提供或一起省略。另譜只可隨原稿提供，須逐一核對 |
| K3b | 有原稿時，清冊曲名須與原稿一致，禁止附聲線、演唱指示或練習編排。沒有原稿時必須附聲線，可另附演唱指示和固定練習編排 |

讀取時先完整檢查，再使用內容。不執行包內任何檔案，也不讀取包外的檔案。

## 交接編訂來源（實驗性）

1. **核對譜本**　主譜的原始位元組摘要須等於 `singing.score.scoreSha256`。依 `singing.score.instrumentScores` 核對每份另譜的摘要、檔名和實際內容。少一份或多一份都要拒收。請確認可分享譜本及私人註記，打包會保留原件。
2. **核對全部選法**　按[編訂稿規則](authoring.md)核對分工、取音和讀音，包含每次反覆。稿中有編排時，還要逐組核對分句、分詞、[切換提示](practice-guide.md#切換唱法)和各選項的文字。參考工具最多核對 256 組，超過就停止。可展開的暫定事項要列入報告，阻止展開的問題會使檢查失敗。
3. **展開指定內容**　曲名取自 `song.title`。依各段預設選項重算 `vocal-lines.json`。稿中有演唱指示或練習編排時，分別展開 `directions.json` 或 `practice-guide.json`。編排保留各選法。演奏對時對應預設唱法。
4. **配對錄音**　聲線摘要依[演奏包版本](performance-package.md#檢查與配對)計算。v0.2 和 v0.1 核對正規化後的聲線，v0 核對原始位元組。無法重算時停止配對。

例如，第二遍可以換部。工具會核對維持原部及改唱另一部這兩種選法。要查非預設唱法的音、字和譜面位置，用[原稿讀取程式庫](authoring.md#在程式裡讀原稿)明示選項。只有預設聲線時，無法得知另一種分工。

器樂音頭、來源對照和未決報告由接收端重算。PDF 可放入 `assets/`。K2 會核對 PDF 摘要，轉錄是否符合原譜仍須另行校對。

## 清冊欄位

附件路徑一律寫成 `assets/檔名`。只使用正斜線，不接受絕對路徑、`..` 或更深的子目錄。壓縮時只加入檔案，請勿另外加入名為 `assets/` 或 `scores/` 的目錄項目。

附件的主檔名用英數字、底線或連字號，以英數字開頭。副檔名限 `.pdf`、`.mp3`、`.m4a`、`.flac`、`.wav`、`.opus`。

<!-- fields: ../schemas/manifest.schema.json -->
### 單曲資料包清冊

| 欄位 | 型別 | 必填 | 說明 |
| --- | --- | --- | --- |
| `format` | `"thaulian.package/v0.8"` | 是 | 單曲資料包的格式識別字。 |
| `id` | 字串 | 是 | 這份編曲的 UUID，以小寫標準格式表示。修訂同一編曲時沿用。 |
| `title` | 字串 | 是 | 曲名。 |
| `files` | 名稱 → 字串 | 是 | 以清冊以外的每個檔案在包內的完整路徑為鍵，值為解壓後原始位元組的 SHA-256 摘要，以小寫十六進位表示。有編訂稿時只收稿和所引的譜，省略可展開的檔案。無稿時須有聲線。 |
<!-- /fields -->

## 用參考工具製作與檢查

```sh
python3 -B tools/package.py pack --format thaulian.package/v0.8 examples/round.json round.thaulian --title '回聲' --id 928ca610-7c5f-48f4-8a98-06046a7a29ec
python3 -B tools/package.py check round.thaulian
```

自己的編曲請產生新的 UUID 並保存下來。每個附件加一個 `--asset 路徑`，打包時只取檔名放入 `assets/`，同名附件須先改名。只交固定聲線時，可用 `--directions` 和 `--practice-guide` 分別加入演唱指示和練習編排。有演奏對時檔時加 `--performances 路徑`，打包後固定為根層的 `performances.json`。`pack` 不會覆蓋既有的檔案。

### 交給別人接著編訂

```sh
python3 -B tools/package.py pack tune.thaulian --id de64f586-9f95-44ed-973c-dfab5f1d7282 --authoring examples/authoring.json --musicxml examples/authoring.musicxml
```

`--authoring` 自動帶入曲名。請勿另附聲線、演唱指示或練習編排。器樂另譜每份加一次 `--instrument-score NAME FILE`，依原稿中的名稱指定檔案。

在 Python 用 `package.pack_authoring(draft, score, output, identity)` 建立 v0.8 包。前三個參數都是 `Path`，最後一個是編曲的 UUID 字串。另譜用 `instrument_scores` 傳入名稱與路徑的對照表。原稿包和固定聲線包均只寫出 v0.8。

`python3 -IB tools/package.py derive tune.thaulian work` 先驗整包，才將稿、譜、即時展開的聲線、演唱指示與練習編排與重算的 `instruments.json`、`sources.json` 和 `report.json` 寫入新目錄。請查看報告中 `authoring` 的逐組核對與 `pending` 等未決項目。缺少原稿或譜的新包只能交接固定唱法，不能用 `derive` 重算。

參考工具最多接受 128 個檔案，壓縮前後各 512 MiB，每個 JSON 8 MiB，每份 MusicXML 32 MiB。另有[讀譜上限](authoring.md#還不支援)與[同唱檢查上限](vocal-lines.md#參考工具的同唱檢查上限)。這些上限只適用於參考工具。

### 用 Python 讀取已檢查的內容

下例使用參考工具 [`package.py`](../tools/package.py) 的介面。讓 Python 能從 `v0/tools` 匯入模組後，可以讀一次單曲包，再分別配對多個[演奏包](performance-package.md)。其他工具可自行設計介面。

```python
from package import read_score, read_performances

score = read_score("song.thaulian")
vocal_lines = score.expanded_files["vocal-lines.json"]
practice_guide = score.expanded_files.get("practice-guide.json")
derived = score.derived
take = read_performances("take.thaulian", score)
timing = take.performances
```

兩個函式都接受路徑字串或 `Path`，檢查失敗會拋出例外。`read_score` 回傳 `ScorePackage`，`read_performances` 回傳 `PerformancePackage`。兩者的 `.manifest` 都是解析後的清冊副本。

`score.files` 依完整路徑提供通過摘要與內容檢查的根層檔案與 `scores/` 譜檔原始位元組，清冊另列，未附的檔案沒有鍵。內附的演奏對時取 `score.files["performances.json"]`。獨立演奏包通過編曲代號、聲線摘要、刻度範圍和聲部分派檢查後，`take.performances` 才提供原始位元組。

`score.expanded_files` 提供唯讀對照表，包含 `score.files` 和從原稿展開的檔案。配對錄音用 `score.vocal_lines_sha256`。兩者都不回寫 ZIP。

有編訂來源時，`score.derived` 提供重算結果的副本，含 `instruments`、`sources` 和 `report` 三個物件。有原稿時，聲線和主譜器樂使用相同的 `ticksPerQuarter`。沒有編訂來源時回傳 `None`，未決事項仍要另查。配對更多演奏包時，不會重讀單曲包或重算編訂來源。

`assets/` 下的 PDF 和音檔只逐段核對摘要，不回傳內容。之後從包中取用附件時，檔案可能已變動，請以讀取時取得的 `.manifest["files"]` 重新核對取出的位元組。

### 本機曲庫

`package.py` 另有 `install` 和 `list`，可把單一資料夾當作本機曲庫。以下是參考工具在單一寫入者環境中的做法。

```sh
python3 -B tools/package.py install examples/round.thaulian library
python3 -B tools/package.py list library
```

參考工具可讀取 v0.7、v0.6、v0.5、v0.4，拒收更早的格式，也不覆寫曲庫裡無法驗讀的包。請保留原件，用原版本工具核對後另存新版，重新確認錄音配對。

同一代號在曲庫裡只留一版。相同的包可以重複安裝。換版前先另存要保留的舊包。工具會驗讀新舊兩包，確認可以更新後，才會提示使用 `--replace`。

| 庫裡已有的包 | 安裝結果 |
| --- | --- |
| 有編訂來源，新包只有聲線 | 保留舊包，列出會消失的來源 |
| 有器樂另譜，新包刪除或改了該譜在 `instrumentScores` 裡的名稱 | 保留舊包，列出原名與譜檔路徑 |
| 同名的器樂另譜換了內容與檔名 | 可以指定更新。要沿用含器樂的錄音，須另核對[演奏內容](performance-package.md#檢查與配對) |
| 不支援的格式或成員、檔案損壞、無法驗讀 | 保留舊包，指出路徑和原因 |
| 代號、包的種類或演奏包所指的編曲與新包不同 | 保留舊包 |

以上保留舊包的情形，即使加上 `--replace` 也不能覆蓋。可以另建曲庫安裝新包，或先把舊包移到安全位置。確認能取回原件後再處理舊檔。

更新允許移除附件、演唱指示、練習編排或內附的演奏對時。命令列會在標準錯誤輸出列出移除的檔名。Python 的 `install` 可傳入 `on_removed`，由工具在取代前以舊包路徑和移除的檔名清單呼叫一次。沒有移除時不呼叫。

取代時整包換新，工具只列出整個移除的檔案。兩包都有 `practice-guide.json` 時，請先核對新版是否保留要交接的[延唱提示判讀](practice-guide.md#延唱提示的理由)。同名檔內少了紀錄不會另行警告，舊紀錄也不會合併進新版。
