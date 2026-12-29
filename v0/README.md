# 合唱曲目資料規格 v0

**交換曲目預設用[單曲資料包](docs/package.md)（`.thaulian`）。** 有原稿就交[原稿與譜](examples/authoring.thaulian)，沒有原稿才交[固定聲線](examples/round.thaulian)。可用 `python3 -B tools/package.py check examples/authoring.thaulian` 檢查第一份範例。

第一次製作練唱資料，從[一首簡單的範例](docs/start.md)開始。接手別人的曲目，先看[各階段需要哪些資料](docs/workflow.md)。文件中的指令都在 `v0/` 執行。

| 想做什麼 | 說明 | JSON Schema | 範例 |
| --- | --- | --- | --- |
| 分享一首曲子 | [單曲資料包](docs/package.md) | [manifest](schemas/manifest.schema.json) | [原稿與譜](examples/authoring.thaulian) · [固定聲線](examples/round.thaulian) |
| 一起編訂樂譜、唱法和練習（實驗性） | [曲目編訂稿](docs/authoring.md) | [authoring](schemas/authoring.schema.json) | [風與雲](examples/authoring.json) |
| 記錄每個人唱的音與詞 | [聲線](docs/vocal-lines.md) | [vocal-lines](schemas/vocal-lines.schema.json) | [反覆與延唱](examples/round.json) |
| 指定怎麼唱 | [演唱指示](docs/directions.md) | [directions](schemas/directions.schema.json) | [漸慢與收音](examples/directions.json) |
| 錄音前分句和出題 | [練習編排](docs/practice-guide.md) | [practice-guide](schemas/practice-guide.schema.json) | [兩句練習](examples/practice-guide.json) |
| 安排可選的唱法 | [替代唱法](docs/routes.md) | [routes](schemas/routes.schema.json) | [三種唱法](examples/choices.json) |
| 標示曲名和語言 | [曲目](docs/supplementary.md#曲名與語言檔) | [song](schemas/song.schema.json) | — |
| 命名練唱路線 | [路線名稱](docs/supplementary.md#路線名稱檔) | [route-names](schemas/route-names.schema.json) | — |
| 指定分組預設 | [分組](docs/supplementary.md#分組預設檔) | [route-defaults](schemas/route-defaults.schema.json) | [分組預設](examples/route-defaults.json) |
| 將錄音對到譜上 | [演奏對時](docs/performances.md) | [performances](schemas/performances.schema.json) | [兩次演奏](examples/performances.json) |
| 另外分享錄音 | [演奏包](docs/performance-package.md) | [performance-package](schemas/performance-package.schema.json) | [打包指令](docs/performance-package.md#參考工具) |
| 交付播放器使用 | [練唱成品](docs/practice.md) | [practice](schemas/practice.schema.json) | [兩部合唱](examples/two-parts.json) |

## 實作與檢查

- 寫播放器時，請看[播放行為](docs/player.md)、[時間與譜位](docs/timing.md)和[音軌與混音](docs/audio.md)。
- [參考工具](tools)用法見各格式說明。[測試](tests)可用 `python3 -I -B tests/run.py` 執行，其他語言可以直接讀[相容性測例](docs/conformance.md)。
- [規格總覽](../README.md)說明版本、共通檢查原則與授權。
