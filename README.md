# DE Podcast Studio — 台灣人 A2→B1 德文時事 Podcast 流水線框架

專為母語為台灣繁體中文、程度 A2→B1 的德文學習者設計的可重複執行 Podcast 產製框架。

## 核心架構特色
- **雙軌純母語隔離＋新一代 Azure DragonHD 引擎**：
  - 台灣主持人（`host_tw`）：`zh-TW-HsiaoChen:DragonLatestNeural`（純道地台灣口音 LLM 語音，48kHz，鎖定不變調以保留四聲與輕聲）。
  - 德國搭檔（`host_de`）：`de-DE-Florian:DragonHDLatestNeural`（貼近 Easy German 的自然日常德語男聲，支援慢速清晰 B1 朗讀與常速閒聊）。
  - 亦完整保留免費 `edge-tts` 降級模式（`--provider edge`），無金鑰也能一鍵產出。
- **可控 SSML 語調與破音字修正**：
  - 腳本可針對特定詞彙標記 `intonation`（轉譯為 W3C SSML `<prosody contour="...">`），例如精準指定德文 `okay?` 句尾上揚。
  - `config/lexicon.yaml` 內建 `zh_tw_polyphone_overrides`（如 `還杯子 → 環杯子`）與 `zh_tw_spoken_overrides`（`B1 → B一`、`LED → L-E-D`），僅作用於語音層、前端逐字稿維持 100% 正確繁體中文。
  - `linter.py` 嚴格阻斷同句混語與中國用語，確保零英文腔德文與道地台灣慣用語。
- **自然對話呼吸感與 A2→B1 思考留白（`audio_master.py` + `sound_design.py`）**：
  - 德文語速專為 A2→B1 校準（慢速逐句 `0.74x`、日常對談 `0.78x`、自然回顧 `0.84x`）。
  - 強制每句德文結束後留白 `>= 1100ms`（完整一秒以上消化時間）、換人對話 `>= 1000ms`（徹底杜絕搶話感），保留自然起尾呼吸音。
  - 溫暖電鋼琴片頭／片尾、分段提示音、輕量壓縮（1.7:1）保留情緒起伏動態 ＋ EBU R128 響度標準化（`-16 LUFS` / `-1.5 dBTP`）。
  - 內嵌 ID3 章節標籤、同步時間軸 Manifest、Anki `.tsv` 與純德文原音單字片段。

## 一鍵流水線指令

```bash
# 1. 抓取今日巴伐利亞／德國時事頭條（Tagesschau API + DW RSS）
python3 news_fetcher.py

# 2. 使用 Azure Speech（預設，需設定 AZURE_SPEECH_RAW_KEY）驗證腳本＋合成＋母帶後製
python3 pipeline.py episodes/ep001_munich_christmas/script.json --provider azure --region eastus

#    （或使用免費 Edge TTS 降級模式）
python3 pipeline.py episodes/ep001_munich_christmas/script.json --provider edge --tw-voice ava

# 3. 執行自動化音訊品質稽核與分章試聽切片
python3 qa_audit.py episodes/ep001_munich_christmas/build/ep001_munich_christmas_manifest.json

# 4. 封裝獨立互動式網頁播放器（含逐字稿同步、單句循環、盲聽模式、MP3/Anki 下載）
python3 build_player.py episodes/ep001_munich_christmas/build/ep001_munich_christmas_manifest.json player.html
```
