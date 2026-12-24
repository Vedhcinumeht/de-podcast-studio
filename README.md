# DE Podcast Studio — 台灣人 A2→B1 德文時事 Podcast 流水線框架 (v2.0)

專為母語為台灣繁體中文、程度 A2→B1 的德文學習者設計的可重複執行 Podcast 產製與逐段品管框架。

## 核心架構特色

### 1. 跨集數標準化五段藍圖（`config/episode_blueprint.yaml`）
所有集數嚴格依序遵循五大教學段落，並由 `linter.py` 與 `review_loop.py` 自動強制驗證：
1. **`01_intro`（開場暖身）**：零廢話直切今日德國時事主題，建立學習情境。
2. **`02_story_slow`（今日新聞實況・慢速逐句）**：`0.74x` 慢速、嚴格「一句一段」、每句後留白 `>= 1200ms` 供 A2 聽眾消化。
3. **`03_breakdown`（焦點對談與單字慢速拼讀）**：台灣生活類比＋B1 句型拆解＋核心單字四段式慢速逐字母拼讀。
4. **`04_story_normal`（完整回顧・自然清楚語速）**：`0.84x` 與慢速版 1:1 逐句對齊重聽，驗證學習成效。
5. **`05_challenge`（互動問答與道別）**：開放式生活提問＋ `>= 4500ms` 主動口說留白＋Lukas 示範回應與道別。

### 2. 中文原稿讀音精準標註與台灣口語校正（`zh_pronunciation.py`）
- 前端逐字稿（`text`）永遠維持 100% 正確台灣繁體中文；語音層自動套用 `zh_pronunciation` 段落標註與 `config/lexicon.yaml` 台灣口語／破音字規則（例如：`狗狗 → 狗勾`、`寶寶 → 寶包`、`還杯子 → 環杯子`、`B1 → B一`、`LED → L-E-D`）。
- 每集自動產出完整注音與校音對照報告（`build/<ep>_zh_pronunciation_report.md`），並針對未複核的三聲疊字與破音字自動提醒。

### 3. 德文 30 字母永久發音庫與慢速拼讀引擎（`assets/audio/de_alphabet/` + `de_spelling.py`）
- 在 `breakdown` 介紹核心單字時，透過 `vocab_drill` 欄位自動合成標準四段拼讀節奏：
  `der Markt` → `der Markt` → `M · A · R · K · T` → `der Markt`（可選接生活例句）。
- 30 個德文字母（`A–Z` ＋ `Ä / Ö / Ü / ß`）全部獨立合成、逐字聽審後永久保存於 `assets/audio/de_alphabet/`（[manifest.json](assets/audio/de_alphabet/manifest.json)）：
  - 使用純淨德文播音男聲 `de-DE-ConradNeural`（`-10%` 語速）搭配杜登標準 IPA 與未完逗號語調切片，徹底消除句尾喉音燒聲（vocal fry），零英文腔。
  - **`ä / ö / ü / ß` 絕不讀原音**，一律明確唸出 `A Umlaut`、`O Umlaut`、`U Umlaut`、`scharfes S`。
  - 每次拼讀皆直接由本機 30 字母庫精準拼接（消耗 `0` Azure 字元），經音訊靜音偵測實測嚴格保證 **`>= 300ms`（0.3 秒）** 間隔。
- 附互動式 **30 字母逐字檢驗台**（`build_alphabet_page.py` → `docs/p/<token>/alphabet.html`），可單顆驗聽或自訂德文單字測試拼讀。

### 4. 片狀音檔儲存、歸檔總目錄與逐段複查回路（`audio_master.py` + `review_loop.py` + `rss_builder.py`）
- 每集建置完成後，除了母帶總檔（`-16 LUFS` / `-1.5 dBTP`）外，會同步將**五大段落母帶切片**（`build/sections/01_intro.mp3`～`05_challenge.mp3`）與**每句獨立片狀音檔**（`build/segments/*.mp3`）完整保留於 repository，方便逐段實聽、稽核與單段熱修復。
- `review_loop.py` 於流水線尾端針對每一段獨立執行發音、30 字母庫完整性、慢速拼讀實測間隔、A2→B1 教學鷹架與聲學響度複查，並產出 `build/<ep>_review_report.md`。
- `rss_builder.py` 會自動同步更新私人 Apple Podcasts RSS（`feed.xml`）、線上歸檔目錄頁（`docs/p/<token>/index.html`）與專案歸檔總表（[episodes/ARCHIVE.md](episodes/ARCHIVE.md)）。

## 一鍵流水線指令

```bash
# 1. 抓取今日巴伐利亞／德國時事頭條（Tagesschau API + DW RSS）
python3 news_fetcher.py

# 2. 驗證腳本＋中文讀音標註報告＋Azure 雙軌合成＋片狀音檔匯出＋逐段複查關卡
python3 pipeline.py episodes/ep003_deutschlandticket_2027/script.json --provider azure --region eastus --strict-review

#    （免費 Edge TTS 備援模式）
python3 pipeline.py episodes/ep003_deutschlandticket_2027/script.json --provider edge --tw-voice ava

# 3. 單獨重製某顆德文字母 / 更新 30 字母檢驗台 / 跑自動化單元測試
python3 build_alphabet_bank.py --only v --force
python3 build_alphabet_page.py
python3 -m unittest discover -s tests -v

# 4. 更新 GitHub Pages 歸檔總目錄、互動播放器、episodes/ARCHIVE.md 與 Private RSS Feed
python3 rss_builder.py
```

## 查詢 Azure Speech 剩餘額度
- Azure Speech 資料平面金鑰（`AZURE_SPEECH_RAW_KEY`）本身不回傳剩餘配額。
- 請登入 **Azure Portal** → 開啟 Speech 資源（`eastus`）→ **Monitoring → Metrics** → 選取 **`Synthesized Characters`（Aggregation: `Sum`，時間範圍：`This month`）** 查看實際已用字元數（亦可在 **Cost Management + Billing → Cost analysis / Free Services** 確認方案與扣款狀態）。
- 專案內每集估算字元數詳見 [episodes/ARCHIVE.md](episodes/ARCHIVE.md)。
