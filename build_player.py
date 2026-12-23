"""
Generates a self-contained, Tailwind-styled interactive Podcast Listening Studio HTML page
from an episode manifest + mastered MP3 + vocab clips + Anki TSV.
Follows generative_ui semantic CSS token guidelines for light/dark theme fidelity.
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>__PAGE_TITLE__</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  <style>
    .seg-active {
      border-color: var(--primary) !important;
      background: color-mix(in srgb, var(--primary) 10%, var(--card)) !important;
      box-shadow: 0 0 0 1px var(--primary);
    }
    .chapter-active {
      background: var(--primary) !important;
      color: var(--primary-foreground) !important;
      border-color: var(--primary) !important;
    }
    input[type="range"] {
      accent-color: var(--primary);
    }
  </style>
</head>
<body class="bg-[var(--background)] text-[var(--foreground)] antialiased m-0 p-0">
  <div class="max-w-4xl mx-auto px-4 py-6 space-y-5">

    <!-- Header Card -->
    <header class="bg-[var(--card)] border border-[var(--border)] rounded-2xl p-5 space-y-4">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <span class="px-2.5 py-0.5 rounded-full font-medium bg-[var(--primary)] text-[var(--primary-foreground)]">__LEVEL__</span>
            <span class="px-2.5 py-0.5 rounded-full border border-[var(--border)] text-[var(--muted-foreground)]">台灣中文 × 德國母語雙軌</span>
            <span class="text-[var(--muted-foreground)] font-mono">__DATE__</span>
          </div>
          <h1 class="text-xl sm:text-2xl font-bold tracking-tight leading-snug pt-1">__EP_TITLE__</h1>
          <p class="text-sm text-[var(--muted-foreground)]">__EP_SUBTITLE__</p>
        </div>
        <div class="flex flex-wrap gap-2 shrink-0">
          <button id="btn-dl-mp3" class="px-3 py-1.5 rounded-lg text-xs font-medium bg-[var(--primary)] text-[var(--primary-foreground)] hover:opacity-90 transition cursor-pointer">
            ⬇ 下載 MP3
          </button>
          <button id="btn-dl-anki" class="px-3 py-1.5 rounded-lg text-xs font-medium border border-[var(--border)] bg-[var(--content)] text-[var(--foreground)] hover:opacity-85 transition cursor-pointer">
            📇 下載 Anki 閃卡 (.tsv)
          </button>
        </div>
      </div>

      <!-- Sticky Audio Controls -->
      <div class="bg-[var(--content)] border border-[var(--border)] rounded-xl p-4 space-y-3">
        <audio id="main-audio" preload="auto"></audio>

        <!-- Timeline Slider -->
        <div class="space-y-1">
          <input id="seek-bar" type="range" min="0" max="1000" value="0" class="w-full cursor-pointer h-2 rounded-lg" />
          <div class="flex justify-between text-xs font-mono tabular-nums text-[var(--muted-foreground)]">
            <span id="time-current">00:00</span>
            <span id="now-playing-label" class="truncate max-w-[60%] text-center text-[var(--foreground)] font-sans">點擊播放開始收聽</span>
            <span id="time-total">00:00</span>
          </div>
        </div>

        <!-- Primary Buttons -->
        <div class="flex flex-wrap items-center justify-between gap-2 pt-1">
          <div class="flex items-center gap-2">
            <button id="btn-back5" class="px-2.5 py-1.5 rounded-lg text-xs border border-[var(--border)] bg-[var(--card)] hover:opacity-80 cursor-pointer">-5秒</button>
            <button id="btn-play" class="px-4 py-1.5 rounded-lg text-sm font-semibold bg-[var(--primary)] text-[var(--primary-foreground)] hover:opacity-90 cursor-pointer min-w-[92px]">▶ 播放</button>
            <button id="btn-fwd5" class="px-2.5 py-1.5 rounded-lg text-xs border border-[var(--border)] bg-[var(--card)] hover:opacity-80 cursor-pointer">+5秒</button>
            <button id="btn-loop-seg" title="單句循環跟讀模式" class="px-2.5 py-1.5 rounded-lg text-xs border border-[var(--border)] bg-[var(--card)] text-[var(--muted-foreground)] hover:opacity-85 cursor-pointer">
              🔁 單句循環：關
            </button>
          </div>

          <div class="flex flex-wrap items-center gap-1.5 text-xs">
            <span class="text-[var(--muted-foreground)] mr-1">語速</span>
            <button data-rate="0.75" class="rate-btn px-2 py-1 rounded border border-[var(--border)] bg-[var(--card)] cursor-pointer">0.75x</button>
            <button data-rate="0.85" class="rate-btn px-2 py-1 rounded border border-[var(--border)] bg-[var(--card)] cursor-pointer">0.85x</button>
            <button data-rate="1" class="rate-btn px-2 py-1 rounded border border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)] cursor-pointer">1.0x</button>
            <button data-rate="1.15" class="rate-btn px-2 py-1 rounded border border-[var(--border)] bg-[var(--card)] cursor-pointer">1.15x</button>
          </div>
        </div>

        <!-- Chapter Pills -->
        <div id="chapters-bar" class="flex items-center gap-1.5 overflow-x-auto pt-1 pb-0.5"></div>
      </div>
    </header>

    <!-- Tabs -->
    <nav class="flex items-center gap-2 border-b border-[var(--border)] overflow-x-auto whitespace-nowrap text-sm">
      <button data-tab="transcript" class="tab-btn px-4 py-2.5 font-semibold border-b-2 border-[var(--primary)] text-[var(--foreground)] cursor-pointer">🎙️ 同步雙語逐字稿</button>
      <button data-tab="vocab" class="tab-btn px-4 py-2.5 font-medium border-b-2 border-transparent text-[var(--muted-foreground)] hover:text-[var(--foreground)] cursor-pointer">📚 B1 核心單字與原音</button>
      <button data-tab="grammar" class="tab-btn px-4 py-2.5 font-medium border-b-2 border-transparent text-[var(--muted-foreground)] hover:text-[var(--foreground)] cursor-pointer">🧩 B1 文法重點與新聞來源</button>
      <button data-tab="voices" class="tab-btn px-4 py-2.5 font-medium border-b-2 border-transparent text-[var(--muted-foreground)] hover:text-[var(--foreground)] cursor-pointer">🎛️ V5 免費 vs V7 Azure 比較</button>
    </nav>

    <!-- Tab 1: Synced Transcript -->
    <section id="tab-transcript" class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span class="text-[var(--muted-foreground)]">點擊任意句子直接跳轉該秒數播放；練盲聽時可先隱藏德文或中文翻譯。</span>
        <div class="flex flex-wrap items-center gap-3">
          <label class="flex items-center gap-1.5 cursor-pointer select-none">
            <input id="toggle-de" type="checkbox" checked class="accent-[var(--primary)]" />
            <span>顯示德文原文</span>
          </label>
          <label class="flex items-center gap-1.5 cursor-pointer select-none">
            <input id="toggle-zh" type="checkbox" checked class="accent-[var(--primary)]" />
            <span>顯示中文翻譯</span>
          </label>
          <label class="flex items-center gap-1.5 cursor-pointer select-none">
            <input id="toggle-autoscroll" type="checkbox" checked class="accent-[var(--primary)]" />
            <span>自動捲動</span>
          </label>
        </div>
      </div>
      <div id="transcript-list" class="space-y-2"></div>
    </section>

    <!-- Tab 2: Vocabulary -->
    <section id="tab-vocab" class="hidden space-y-3">
      <p class="text-xs text-[var(--muted-foreground)]">名詞依德國教材慣例標示詞性（陽性 der / 陰性 die / 中性 das），點擊喇叭可單獨反覆聽 Lukas 的純德文示範發音。</p>
      <div id="vocab-grid" class="grid grid-cols-1 md:grid-cols-2 gap-3"></div>
    </section>

    <!-- Tab 3: Grammar & Sources -->
    <section id="tab-grammar" class="hidden space-y-4">
      <div id="grammar-box" class="bg-[var(--card)] border border-[var(--border)] rounded-xl p-5 space-y-4"></div>
      <div class="bg-[var(--card)] border border-[var(--border)] rounded-xl p-5 space-y-2">
        <h3 class="text-sm font-semibold">📰 本集真實新聞來源</h3>
        <ul id="sources-list" class="list-disc pl-5 text-xs space-y-1 text-[var(--link)]"></ul>
      </div>
    </section>

    <!-- Tab 4: Voice Engine A/B Comparison -->
    <section id="tab-voices" class="hidden space-y-3">
      <div class="bg-[var(--card)] border border-[var(--border)] rounded-xl p-4 space-y-2">
        <h3 class="text-sm font-bold">🎛️ 語音引擎與節奏進化：免費 Edge (V5) vs Azure DragonHD 慢速思考版 (V7)</h3>
        <p class="text-xs text-[var(--muted-foreground)] leading-relaxed">
          V7 主音軌採用 <strong>Azure Speech 48kHz DragonHD 雙軌</strong>（<code>zh-TW-HsiaoChen:DragonLatestNeural</code> × <code>de-DE-Florian:DragonHDLatestNeural</code>），專為 A2→B1 放慢德文語速（0.74x～0.84x）、每句德文皆拆成獨立段落並留出 <strong>1.1～1.25 秒思考空檔</strong>，且徹底移除節目規則廢話。
        </p>
      </div>
      <div id="voice-ab-grid" class="grid grid-cols-1 md:grid-cols-3 gap-3"></div>
    </section>

  </div>

  <script>
    const MANIFEST = __MANIFEST_JSON__;
    const MAIN_AUDIO_B64 = "__MAIN_AUDIO_B64__";
    const VOCAB_CLIPS_B64 = __VOCAB_CLIPS_JSON__;
    const VOICE_AB_CLIPS = __VOICE_AB_JSON__;
    const ANKI_TSV_TEXT = __ANKI_TSV_JSON__;

    function fmtTime(sec) {
      if (!isFinite(sec) || sec < 0) return "00:00";
      const m = Math.floor(sec / 60);
      const s = Math.floor(sec % 60);
      return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    }

    function b64ToBlob(b64, mime) {
      const bin = atob(b64);
      const len = bin.length;
      const bytes = new Uint8Array(len);
      for (let i = 0; i < len; i++) bytes[i] = bin.charCodeAt(i);
      return new Blob([bytes], { type: mime });
    }

    const audio = document.getElementById("main-audio");
    const mp3Blob = b64ToBlob(MAIN_AUDIO_B64, "audio/mpeg");
    const mp3Url = URL.createObjectURL(mp3Blob);
    audio.src = mp3Url;

    const seekBar = document.getElementById("seek-bar");
    const btnPlay = document.getElementById("btn-play");
    const btnLoop = document.getElementById("btn-loop-seg");
    const timeCurr = document.getElementById("time-current");
    const timeTotal = document.getElementById("time-total");
    const nowLabel = document.getElementById("now-playing-label");

    let loopSegment = false;
    let activeSegIdx = -1;
    let isSeeking = false;

    audio.addEventListener("loadedmetadata", () => {
      timeTotal.textContent = fmtTime(audio.duration);
    });

    btnPlay.addEventListener("click", () => {
      if (audio.paused) audio.play();
      else audio.pause();
    });
    audio.addEventListener("play", () => { btnPlay.textContent = "⏸ 暫停"; });
    audio.addEventListener("pause", () => { btnPlay.textContent = "▶ 播放"; });

    document.getElementById("btn-back5").addEventListener("click", () => {
      audio.currentTime = Math.max(0, audio.currentTime - 5);
    });
    document.getElementById("btn-fwd5").addEventListener("click", () => {
      audio.currentTime = Math.min(audio.duration || 0, audio.currentTime + 5);
    });

    btnLoop.addEventListener("click", () => {
      loopSegment = !loopSegment;
      btnLoop.textContent = loopSegment ? "🔁 單句循環：開" : "🔁 單句循環：關";
      if (loopSegment) {
        btnLoop.classList.add("border-[var(--primary)]", "text-[var(--primary)]");
      } else {
        btnLoop.classList.remove("border-[var(--primary)]", "text-[var(--primary)]");
      }
    });

    document.querySelectorAll(".rate-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        const r = parseFloat(btn.dataset.rate);
        audio.playbackRate = r;
        document.querySelectorAll(".rate-btn").forEach(b => {
          b.className = "rate-btn px-2 py-1 rounded border border-[var(--border)] bg-[var(--card)] cursor-pointer";
        });
        btn.className = "rate-btn px-2 py-1 rounded border border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)] cursor-pointer";
      });
    });

    seekBar.addEventListener("input", () => { isSeeking = true; });
    seekBar.addEventListener("change", () => {
      if (audio.duration) audio.currentTime = (seekBar.value / 1000) * audio.duration;
      isSeeking = false;
    });

    // Chapters bar
    const chaptersBar = document.getElementById("chapters-bar");
    MANIFEST.chapters.forEach((ch, idx) => {
      const b = document.createElement("button");
      b.className = "chapter-btn shrink-0 px-2.5 py-1 rounded-full text-xs border border-[var(--border)] bg-[var(--card)] text-[var(--foreground)] hover:opacity-85 cursor-pointer transition";
      b.dataset.idx = idx;
      b.textContent = `${ch.title} (${fmtTime(ch.start_ms / 1000)})`;
      b.addEventListener("click", () => {
        audio.currentTime = ch.start_ms / 1000;
        audio.play();
      });
      chaptersBar.appendChild(b);
    });

    // Transcript list
    const listEl = document.getElementById("transcript-list");
    const segEls = [];
    let lastSec = null;
    const secTitles = Object.fromEntries(MANIFEST.chapters.map(c => [c.section, c.title]));

    MANIFEST.segments.forEach((seg, idx) => {
      if (seg.section !== lastSec) {
        const h = document.createElement("div");
        h.className = "pt-3 pb-1 text-xs font-semibold uppercase tracking-wide text-[var(--muted-foreground)]";
        h.textContent = secTitles[seg.section] || seg.section;
        listEl.appendChild(h);
        lastSec = seg.section;
      }
      const card = document.createElement("div");
      card.className = "seg-card bg-[var(--card)] border border-[var(--border)] rounded-xl p-3.5 cursor-pointer hover:border-[var(--primary)] transition space-y-1";
      const isDe = seg.lang === "de-DE";
      const badge = isDe
        ? `<span class="px-2 py-0.5 rounded text-xs font-medium bg-[var(--secondary)] text-[var(--secondary-foreground)]">🇩🇪 Lukas · Deutsch</span>`
        : `<span class="px-2 py-0.5 rounded text-xs font-medium border border-[var(--border)] text-[var(--muted-foreground)]">🇹🇼 小安 · 台灣中文</span>`;
      const shadowTag = seg.shadowing_hint
        ? `<span class="px-2 py-0.5 rounded text-xs font-medium border border-[var(--border)] text-[var(--warning)]">🎙️ 跟讀留白</span>`
        : "";
      const speedTag = isDe && seg.rate < 0.9
        ? `<span class="text-xs text-[var(--muted-foreground)] font-mono">${Math.round(seg.rate * 100)}% 慢速</span>`
        : "";

      const drillTag = seg.vocab_drill
        ? `<span class="px-2 py-0.5 rounded text-xs font-medium border border-[var(--border)] text-[var(--primary)]">🔤 慢速拼讀</span>`
        : "";
      const drillLine = seg.vocab_drill && seg.vocab_drill.display_spelling
        ? `<p class="de-text text-xs font-mono text-[var(--primary)] pt-0.5">${seg.vocab_drill.phrase} · ${seg.vocab_drill.display_spelling}</p>`
        : "";

      card.innerHTML = `
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-1.5">${badge}${drillTag}${shadowTag}${speedTag}</div>
          <span class="text-xs font-mono tabular-nums text-[var(--muted-foreground)]">${fmtTime(seg.start_ms / 1000)}</span>
        </div>
        <p class="text-sm leading-relaxed ${isDe ? 'de-text font-medium' : 'zh-host-text'}">${seg.text}</p>
        ${drillLine}
        ${seg.translation_zh ? `<p class="zh-trans-text text-xs text-[var(--muted-foreground)] leading-relaxed">${seg.translation_zh}</p>` : ""}
      `;
      card.addEventListener("click", () => {
        activeSegIdx = idx;
        audio.currentTime = seg.start_ms / 1000;
        audio.play();
        highlightSeg(idx, false);
      });
      listEl.appendChild(card);
      segEls.push(card);
    });

    function highlightSeg(idx, shouldScroll) {
      segEls.forEach((el, i) => el.classList.toggle("seg-active", i === idx));
      if (idx >= 0 && idx < MANIFEST.segments.length) {
        const seg = MANIFEST.segments[idx];
        nowLabel.textContent = `${seg.lang === "de-DE" ? "🇩🇪 Lukas" : "🇹🇼 小安"}｜${seg.text.slice(0, 32)}${seg.text.length > 32 ? "…" : ""}`;
        if (shouldScroll && document.getElementById("toggle-autoscroll").checked) {
          segEls[idx].scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      }
    }

    audio.addEventListener("timeupdate", () => {
      const tMs = audio.currentTime * 1000;
      timeCurr.textContent = fmtTime(audio.currentTime);
      if (!isSeeking && audio.duration) {
        seekBar.value = Math.round((audio.currentTime / audio.duration) * 1000);
      }
      if (loopSegment && activeSegIdx >= 0) {
        const cur = MANIFEST.segments[activeSegIdx];
        if (tMs >= cur.end_ms + 120) {
          audio.currentTime = cur.start_ms / 1000;
          return;
        }
      }
      let found = -1;
      for (let i = 0; i < MANIFEST.segments.length; i++) {
        const s = MANIFEST.segments[i];
        if (tMs >= s.start_ms - 80 && tMs <= s.end_ms + 300) {
          found = i;
          break;
        }
      }
      if (found !== -1 && found !== activeSegIdx) {
        activeSegIdx = found;
        highlightSeg(found, true);
      }
      let chIdx = 0;
      for (let i = 0; i < MANIFEST.chapters.length; i++) {
        if (tMs >= MANIFEST.chapters[i].start_ms - 200) chIdx = i;
      }
      document.querySelectorAll(".chapter-btn").forEach((b, i) => {
        b.classList.toggle("chapter-active", i === chIdx);
      });
    });

    // Blind listening toggles
    document.getElementById("toggle-de").addEventListener("change", e => {
      document.querySelectorAll(".de-text").forEach(el => {
        el.style.filter = e.target.checked ? "none" : "blur(6px)";
      });
    });
    document.getElementById("toggle-zh").addEventListener("change", e => {
      document.querySelectorAll(".zh-trans-text").forEach(el => {
        el.classList.toggle("hidden", !e.target.checked);
      });
    });

    // Tabs
    document.querySelectorAll(".tab-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach(b => {
          b.className = "tab-btn px-4 py-2.5 font-medium border-b-2 border-transparent text-[var(--muted-foreground)] hover:text-[var(--foreground)] cursor-pointer";
        });
        btn.className = "tab-btn px-4 py-2.5 font-semibold border-b-2 border-[var(--primary)] text-[var(--foreground)] cursor-pointer";
        ["transcript", "vocab", "grammar", "voices"].forEach(t => {
          document.getElementById(`tab-${t}`).classList.toggle("hidden", t !== target);
        });
      });
    });

    // Vocab Cards
    const vocabGrid = document.getElementById("vocab-grid");
    const genderBadge = g => {
      if (g === "der") return `<span class="px-2 py-0.5 rounded text-xs font-mono font-semibold bg-[var(--chart-1)]/15 text-[var(--chart-1)]">der 陽性</span>`;
      if (g === "die") return `<span class="px-2 py-0.5 rounded text-xs font-mono font-semibold bg-[var(--chart-2)]/15 text-[var(--chart-2)]">die 陰性</span>`;
      if (g === "das") return `<span class="px-2 py-0.5 rounded text-xs font-mono font-semibold bg-[var(--chart-3)]/15 text-[var(--chart-3)]">das 中性</span>`;
      return `<span class="px-2 py-0.5 rounded text-xs font-mono font-semibold border border-[var(--border)] text-[var(--muted-foreground)]">${g}</span>`;
    };
    const clipUrls = {};
    for (const [k, b64] of Object.entries(VOCAB_CLIPS_B64)) {
      clipUrls[k] = URL.createObjectURL(b64ToBlob(b64, "audio/mpeg"));
    }
    const clipPlayer = new Audio();
    MANIFEST.vocabulary.forEach(v => {
      const card = document.createElement("div");
      card.className = "bg-[var(--card)] border border-[var(--border)] rounded-xl p-4 space-y-2";
      const hasClip = v.anki_clip_name && clipUrls[v.anki_clip_name];
      card.innerHTML = `
        <div class="flex items-start justify-between gap-2">
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              ${genderBadge(v.gender || "")}
              <span class="text-xs font-mono text-[var(--muted-foreground)]">${v.ipa || ""}</span>
            </div>
            <h4 class="text-base font-bold pt-1">${v.german}</h4>
            <p class="text-sm text-[var(--primary)] font-medium">${v.meaning_tw}</p>
          </div>
          ${hasClip ? `<button class="play-vocab px-2.5 py-1.5 rounded-lg text-xs border border-[var(--border)] bg-[var(--content)] hover:border-[var(--primary)] cursor-pointer shrink-0">🔊 示範發音</button>` : ""}
        </div>
        <div class="pt-1 border-t border-[var(--border)] text-xs space-y-0.5">
          <p class="font-medium">${v.example_de}</p>
          <p class="text-[var(--muted-foreground)]">${v.example_tw}</p>
        </div>
      `;
      if (hasClip) {
        card.querySelector(".play-vocab").addEventListener("click", () => {
          audio.pause();
          clipPlayer.src = clipUrls[v.anki_clip_name];
          clipPlayer.play();
        });
      }
      vocabGrid.appendChild(card);
    });

    // Voice A/B Cards
    const abGrid = document.getElementById("voice-ab-grid");
    VOICE_AB_CLIPS.forEach(item => {
      const url = URL.createObjectURL(b64ToBlob(item.b64, "audio/mpeg"));
      const card = document.createElement("div");
      card.className = "bg-[var(--card)] border border-[var(--border)] rounded-xl p-4 flex flex-col justify-between gap-3";
      card.innerHTML = `
        <div class="space-y-1.5">
          <div class="flex items-center justify-between gap-2">
            <span class="text-sm font-bold">${item.label}</span>
            ${item.badge ? `<span class="px-2 py-0.5 rounded-full text-xs font-medium bg-[var(--primary)] text-[var(--primary-foreground)]">${item.badge}</span>` : ""}
          </div>
          <p class="text-xs text-[var(--muted-foreground)] leading-relaxed">${item.desc}</p>
        </div>
        <button class="play-ab w-full py-2 rounded-lg text-xs font-medium border border-[var(--border)] bg-[var(--content)] hover:border-[var(--primary)] cursor-pointer">
          🔊 試聽對照片段
        </button>
      `;
      card.querySelector(".play-ab").addEventListener("click", () => {
        audio.pause();
        clipPlayer.src = url;
        clipPlayer.play();
      });
      abGrid.appendChild(card);
    });

    // Grammar Focus
    const gbox = document.getElementById("grammar-box");
    const gf = MANIFEST.grammar_focus || {};
    gbox.innerHTML = `<h3 class="text-base font-bold">${gf.title || "B1 文法焦點"}</h3>` +
      (gf.points || []).map(p => `
        <div class="bg-[var(--content)] border border-[var(--border)] rounded-lg p-3.5 space-y-1.5">
          <div class="font-mono text-xs font-semibold text-[var(--primary)]">${p.pattern}</div>
          <p class="text-sm leading-relaxed">${p.explanation_tw}</p>
          <div class="pt-1 text-xs space-y-0.5 border-t border-[var(--border)]">
            <p class="font-medium">🇩🇪 ${p.example_de}</p>
            <p class="text-[var(--muted-foreground)]">🇹🇼 ${p.example_tw}</p>
          </div>
        </div>
      `).join("");

    // Sources
    const srcList = document.getElementById("sources-list");
    (MANIFEST.source_urls || []).forEach(u => {
      const li = document.createElement("li");
      li.innerHTML = `<a href="${u}" target="_blank" rel="noopener" class="underline break-all">${u}</a>`;
      srcList.appendChild(li);
    });

    // Downloads
    document.getElementById("btn-dl-mp3").addEventListener("click", () => {
      const a = document.createElement("a");
      a.href = mp3Url;
      a.download = `${MANIFEST.episode_id}.mp3`;
      a.click();
    });
    document.getElementById("btn-dl-anki").addEventListener("click", () => {
      const blob = new Blob([ANKI_TSV_TEXT], { type: "text/tab-separated-values;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${MANIFEST.episode_id}_anki.tsv`;
      a.click();
    });
  </script>
</body>
</html>
"""


def build_player_html(manifest_path: Path, out_html: Path, audition_dir: Path | None = None) -> Path:
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    mp3_path = Path(manifest["mp3_path"])
    if not mp3_path.exists():
        mp3_path = manifest_path.parent / mp3_path.name
    mp3_bytes = mp3_path.read_bytes()
    mp3_b64 = base64.b64encode(mp3_bytes).decode("ascii")

    vocab_clips: dict[str, str] = {}
    clips_dir = mp3_path.parent / "vocab_clips"
    if clips_dir.exists():
        for f in sorted(clips_dir.glob("*.mp3")):
            vocab_clips[f.stem] = base64.b64encode(f.read_bytes()).decode("ascii")

    voice_ab: list[dict[str, str]] = []
    aud = audition_dir or (Path(__file__).parent / "audition")
    ab_specs = [
        ("ab_v7_azure_intro.mp3", "V7 主音軌｜Azure DragonHD 慢速思考版", "V7 採用",
         "HsiaoChen:DragonLatestNeural × Florian:DragonHDLatestNeural。A2 友善德文語速（0.74x～0.84x）、每句留白 1.1–1.25 秒思考時間、零廢話直切主題。"),
        ("ab_v5_edge_intro.mp3", "V5 對照｜免費 Edge TTS 雙軌", "免費備援",
         "無需 API Key 的免費上限版本（AvaMultilingual × Jonas），可直接對比語音真實度、台灣腔道地度與對話呼吸節奏。"),
        ("ab_v6_ava_dragonhd.mp3", "備選女聲｜Azure Ava DragonHD", "",
         "若偏好更偏「深夜 Podcast 溫暖播報感」的中文聲線，可一行切換 --tw-voice ava_dragon。"),
    ]
    for fname, label, badge, desc in ab_specs:
        fp = aud / fname
        if fp.exists():
            voice_ab.append({
                "label": label,
                "badge": badge,
                "desc": desc,
                "b64": base64.b64encode(fp.read_bytes()).decode("ascii"),
            })

    anki_text = ""
    if manifest.get("anki_tsv_path"):
        anki_path = Path(manifest["anki_tsv_path"])
        if not anki_path.exists():
            anki_path = manifest_path.parent / anki_path.name
        if anki_path.exists():
            anki_text = anki_path.read_text(encoding="utf-8")

    html = (
        HTML_TEMPLATE
        .replace("__PAGE_TITLE__", manifest.get("title", "德文時事小教室"))
        .replace("__LEVEL__", manifest.get("level", "A2 → B1"))
        .replace("__DATE__", manifest.get("date", ""))
        .replace("__EP_TITLE__", manifest.get("title", ""))
        .replace("__EP_SUBTITLE__", manifest.get("subtitle", ""))
        .replace("__MANIFEST_JSON__", json.dumps(manifest, ensure_ascii=False))
        .replace("__MAIN_AUDIO_B64__", mp3_b64)
        .replace("__VOCAB_CLIPS_JSON__", json.dumps(vocab_clips, ensure_ascii=False))
        .replace("__VOICE_AB_JSON__", json.dumps(voice_ab, ensure_ascii=False))
        .replace("__ANKI_TSV_JSON__", json.dumps(anki_text, ensure_ascii=False))
    )
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    print(f"Built self-contained interactive player: {out_html} ({out_html.stat().st_size / 1024:.1f} KB)")
    return out_html


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python build_player.py <manifest.json> <output.html>")
        sys.exit(2)
    build_player_html(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
