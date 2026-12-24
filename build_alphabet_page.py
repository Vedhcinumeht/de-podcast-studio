#!/usr/bin/env python3
"""
Builds a self-contained mobile-friendly interactive 30-letter German Pronunciation Bank
audition page (`alphabet.html`) embedding all 30 audited MP3s from `assets/audio/de_alphabet/`.

Features:
- Tap any individual letter (A-Z, Ä, Ö, Ü, ß) to inspect clarity, IPA, duration, and loudness
- One-tap sequential playback of all 30 letters with live active-card highlight
- One-tap confusable pairs audition (B/P, D/T, G/K, M/N, E/I, O/U, F/V/W, C/S/Z, Ä/Ö/Ü/ß)
- Live custom German word speller with adjustable inter-letter gap slider (300ms-600ms)
"""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_BANK_DIR = ROOT / "assets" / "audio" / "de_alphabet"


def build_alphabet_page(bank_dir: Path, out_html: Path) -> Path:
    manifest = json.loads((bank_dir / "manifest.json").read_text(encoding="utf-8"))
    order = manifest["order"]
    letters_payload = []

    for ch in order:
        meta = manifest["letters"][ch]
        mp3_bytes = (bank_dir / meta["file"]).read_bytes()
        b64 = base64.b64encode(mp3_bytes).decode("ascii")
        letters_payload.append({
            "char": ch,
            "code": meta["code"],
            "display": meta["display"],
            "spoken_label": meta["spoken_label"],
            "ipa": meta["ipa"],
            "duration_ms": meta["duration_ms"],
            "rms_dbfs": meta["rms_dbfs"],
            "peak_dbfs": meta["peak_dbfs"],
            "audited": meta.get("audited", False),
            "data_uri": f"data:audio/mpeg;base64,{b64}",
        })

    payload_json = json.dumps({
        "voice": manifest.get("voice", ""),
        "audited_at": manifest.get("audited_at", ""),
        "letters": letters_payload,
    }, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>德文 30 字母發音庫逐字檢驗台｜DE Podcast Studio</title>
<style>
  :root {{
    --bg: #0f172a;
    --card: #1e293b;
    --card-hover: #273549;
    --accent: #38bdf8;
    --accent-soft: rgba(56, 189, 248, 0.16);
    --special: #f59e0b;
    --special-soft: rgba(245, 158, 11, 0.16);
    --ok: #22c55e;
    --text: #f8fafc;
    --muted: #94a3b8;
    --border: rgba(148, 163, 184, 0.22);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Noto Sans TC", sans-serif;
    background: var(--bg);
    color: var(--text);
    padding: 18px 14px 48px;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 820px; margin: 0 auto; }}
  h1 {{ font-size: 1.35rem; margin: 0 0 6px; }}
  .sub {{ color: var(--muted); font-size: 0.9rem; margin: 0 0 16px; }}
  .badge {{
    display: inline-block;
    background: rgba(34, 197, 94, 0.16);
    color: #86efac;
    border: 1px solid rgba(34, 197, 94, 0.35);
    border-radius: 999px;
    padding: 3px 10px;
    font-size: 0.78rem;
    font-weight: 600;
    margin-bottom: 12px;
  }}
  .panel {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 14px;
    margin-bottom: 16px;
  }}
  .panel h2 {{ font-size: 1rem; margin: 0 0 10px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  button {{
    border: 1px solid var(--border);
    background: #0f172a;
    color: var(--text);
    border-radius: 10px;
    padding: 9px 13px;
    font-size: 0.9rem;
    font-weight: 600;
    cursor: pointer;
    -webkit-tap-highlight-color: transparent;
  }}
  button.primary {{
    background: var(--accent);
    color: #082f49;
    border-color: var(--accent);
  }}
  button.danger {{
    background: rgba(239, 68, 68, 0.18);
    color: #fca5a5;
    border-color: rgba(239, 68, 68, 0.4);
  }}
  button:active {{ transform: scale(0.97); }}
  .speller-row {{
    display: flex;
    gap: 8px;
    margin-bottom: 10px;
  }}
  input[type="text"] {{
    flex: 1;
    background: #0f172a;
    border: 1px solid var(--border);
    border-radius: 10px;
    color: var(--text);
    padding: 10px 12px;
    font-size: 1rem;
  }}
  .slider-row {{
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 0.85rem;
    color: var(--muted);
    margin-top: 8px;
  }}
  .slider-row input {{ flex: 1; }}
  .grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(105px, 1fr));
    gap: 9px;
  }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 11px 8px;
    text-align: center;
    cursor: pointer;
    transition: transform 0.1s ease, border-color 0.12s ease, background 0.12s ease;
    user-select: none;
    -webkit-tap-highlight-color: transparent;
  }}
  .card:hover {{ background: var(--card-hover); }}
  .card.special {{
    border-color: rgba(245, 158, 11, 0.45);
    background: linear-gradient(180deg, rgba(245, 158, 11, 0.10), var(--card));
  }}
  .card.active {{
    border-color: var(--accent);
    background: var(--accent-soft);
    transform: scale(1.04);
    box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.35);
  }}
  .card.special.active {{
    border-color: var(--special);
    background: var(--special-soft);
    box-shadow: 0 0 0 2px rgba(245, 158, 11, 0.35);
  }}
  .ch {{ font-size: 1.55rem; font-weight: 800; line-height: 1.15; }}
  .ipa {{ font-size: 0.78rem; color: var(--accent); font-family: ui-monospace, Menlo, monospace; margin-top: 3px; }}
  .card.special .ipa {{ color: #fcd34d; }}
  .meta {{ font-size: 0.72rem; color: var(--muted); margin-top: 3px; }}
  .status {{ font-size: 0.85rem; color: #bae6fd; margin-top: 8px; min-height: 1.3em; }}
  .pairs {{ display: flex; flex-wrap: wrap; gap: 7px; }}
  .pairs button {{ font-size: 0.82rem; padding: 7px 11px; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="badge">30/30 已逐字聽審建庫 · 48kHz Duden IPA · -18 dBFS 響度統一</div>
  <h1>德文 30 字母發音庫逐字檢驗台</h1>
  <p class="sub">每個字母（A–Z 與 Ä / Ö / Ü / ß）皆獨立合成並永久存於 <code>assets/audio/de_alphabet/</code>。點擊任一張字母卡即可單獨驗聽清晰度。</p>

  <div class="panel">
    <h2>快速批次檢驗</h2>
    <div class="controls">
      <button class="primary" onclick="playAll()">▶ 依序驗聽全部 30 個字母</button>
      <button class="danger" onclick="stopPlayback()">■ 停止播放</button>
    </div>
    <div style="margin-top:12px;">
      <div style="font-size:0.82rem;color:var(--muted);margin-bottom:6px;">易混淆子母音配對對照（點選直接連播）：</div>
      <div class="pairs">
        <button onclick="playChars(['b','p'])">B / P</button>
        <button onclick="playChars(['d','t'])">D / T</button>
        <button onclick="playChars(['g','k'])">G / K</button>
        <button onclick="playChars(['m','n'])">M / N</button>
        <button onclick="playChars(['e','i'])">E / I</button>
        <button onclick="playChars(['o','u'])">O / U</button>
        <button onclick="playChars(['f','v','w'])">F / V / W</button>
        <button onclick="playChars(['c','s','z'])">C / S / Z</button>
        <button onclick="playChars(['ä','ö','ü','ß'])">Ä / Ö / Ü / ß</button>
      </div>
    </div>
    <div class="status" id="status">準備就緒 — 點擊任一字母開始試聽</div>
  </div>

  <div class="panel">
    <h2>實詞慢速拼讀試聽（直接以 30 字母庫即時拼接）</h2>
    <div class="speller-row">
      <input id="wordInput" type="text" value="Böller" placeholder="輸入任意德文單字（支援 ä ö ü ß）">
      <button class="primary" onclick="spellWord(document.getElementById('wordInput').value)">▶ 慢速拼讀</button>
    </div>
    <div class="pairs">
      <button onclick="setAndSpell('Böller')">Böller</button>
      <button onclick="setAndSpell('Straße')">Straße</button>
      <button onclick="setAndSpell('Glühwein')">Glühwein</button>
      <button onclick="setAndSpell('Christkindlmärkte')">Christkindlmärkte</button>
      <button onclick="setAndSpell('Tassenpfand')">Tassenpfand</button>
      <button onclick="setAndSpell('Feuerwerksverbot')">Feuerwerksverbot</button>
    </div>
    <div class="slider-row">
      <span>字母間隔：</span>
      <input id="gapSlider" type="range" min="300" max="600" step="25" value="350" oninput="document.getElementById('gapVal').textContent=this.value+' ms'">
      <strong id="gapVal" style="color:var(--text);min-width:56px;">350 ms</strong>
    </div>
  </div>

  <div class="grid" id="grid"></div>
</div>

<script>
const BANK = {payload_json};
const BY_CHAR = {{}};
const AUDIO_MAP = {{}};
let playToken = 0;
let currentAudio = null;

const grid = document.getElementById("grid");
const statusEl = document.getElementById("status");

BANK.letters.forEach(item => {{
  BY_CHAR[item.char] = item;
  const el = document.createElement("div");
  const isSpec = ["ä","ö","ü","ß"].includes(item.char);
  el.className = "card" + (isSpec ? " special" : "");
  el.id = "card-" + item.code;
  el.innerHTML = `
    <div class="ch">${{item.display}}</div>
    <div class="ipa">/${{item.ipa}}/</div>
    <div class="meta">${{item.spoken_label}}</div>
    <div class="meta">${{item.duration_ms}}ms · ${{item.rms_dbfs}}dB</div>
  `;
  el.onclick = () => playChars([item.char]);
  grid.appendChild(el);
}});

function clearActive() {{
  document.querySelectorAll(".card.active").forEach(c => c.classList.remove("active"));
}}

function stopPlayback() {{
  playToken++;
  if (currentAudio) {{
    currentAudio.pause();
    currentAudio.currentTime = 0;
    currentAudio = null;
  }}
  clearActive();
  statusEl.textContent = "已停止播放";
}}

function playOne(char) {{
  return new Promise(resolve => {{
    const item = BY_CHAR[char];
    if (!item) {{ resolve(); return; }}
    clearActive();
    const card = document.getElementById("card-" + item.code);
    if (card) card.classList.add("active");
    statusEl.textContent = `播放中：${{item.display}} — ${{item.spoken_label}}  /${{item.ipa}}/ (${{item.duration_ms}}ms)`;
    const audio = new Audio(item.data_uri);
    currentAudio = audio;
    audio.onended = () => resolve();
    audio.onerror = () => resolve();
    audio.play().catch(() => resolve());
  }});
}}

function sleep(ms) {{
  return new Promise(r => setTimeout(r, ms));
}}

async function playChars(chars) {{
  const myToken = ++playToken;
  if (currentAudio) {{ currentAudio.pause(); currentAudio = null; }}
  const gapMs = parseInt(document.getElementById("gapSlider").value || "350", 10);
  for (let i = 0; i < chars.length; i++) {{
    if (myToken !== playToken) return;
    const ch = chars[i].toLowerCase();
    if (ch === " ") {{
      await sleep(gapMs + 320);
      continue;
    }}
    if (!BY_CHAR[ch]) continue;
    await playOne(ch);
    if (myToken !== playToken) return;
    if (i < chars.length - 1) await sleep(gapMs);
  }}
  if (myToken === playToken) {{
    clearActive();
    statusEl.textContent = "播放完畢";
  }}
}}

function playAll() {{
  playChars(BANK.letters.map(x => x.char));
}}

function spellWord(word) {{
  const clean = (word || "").trim();
  if (!clean) return;
  playChars(Array.from(clean));
}}

function setAndSpell(word) {{
  document.getElementById("wordInput").value = word;
  spellWord(word);
}}
</script>
</body>
</html>
"""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")
    print(f"Built 30-letter interactive audition page -> {out_html} ({out_html.stat().st_size:,} bytes)")
    return out_html


def main() -> None:
    parser = argparse.ArgumentParser(description="Build interactive 30-letter German pronunciation audition page.")
    parser.add_argument("--bank-dir", default=str(DEFAULT_BANK_DIR))
    parser.add_argument("--out", default=str(ROOT / "docs" / "p" / "9e2eeacc9dddf302" / "alphabet.html"))
    args = parser.parse_args()
    build_alphabet_page(Path(args.bank_dir), Path(args.out))


if __name__ == "__main__":
    main()
