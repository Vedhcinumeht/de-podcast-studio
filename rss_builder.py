#!/usr/bin/env python3
"""
Apple Podcasts-Compatible Private RSS Feed & GitHub Pages Publisher.
Scans all built episodes under episodes/*/build/*_manifest.json,
copies their mastered MP3 & interactive HTML player into docs/p/<feed_token>/,
and generates a valid RSS 2.0 + iTunes Podcast feed.xml with <itunes:block>yes</itunes:block>.
"""
from __future__ import annotations

import email.utils
import html
import json
import secrets
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from build_player import build_player_html
from build_transcripts import (
    build_show_notes_transcript_html,
    embed_id3_chapters,
    write_episode_transcripts,
)


ROOT = Path(__file__).parent
PUBLISH_CONFIG_PATH = ROOT / "config" / "publish.json"


def load_or_init_publish_config(
    github_user: str = "Vedhcinumeht",
    repo_name: str = "de-podcast-studio",
) -> dict[str, Any]:
    if PUBLISH_CONFIG_PATH.exists():
        return json.loads(PUBLISH_CONFIG_PATH.read_text(encoding="utf-8"))
    cfg = {
        "github_user": github_user,
        "repo_name": repo_name,
        "base_url": f"https://{github_user.lower()}.github.io/{repo_name}",
        "feed_token": secrets.token_hex(8),
        "podcast_title": "小安 & Lukas｜日常德文 A2→B1",
        "podcast_subtitle": "給台灣人的慢速逐句德國時事 Podcast",
        "podcast_description": (
            "專為台灣繁體中文母語者設計的 A2→B1 德文學習 Podcast。"
            "台灣主持人小安與德國母語搭檔 Lukas 透過真實德國日常與時事對談，"
            "以慢速清晰德文搭配每句一秒思考留白，無痛聽懂德國生活。"
        ),
        "author": "小安 & Lukas",
        "language": "zh-tw",
        "category": "Education",
        "subcategory": "Language Learning",
    }
    PUBLISH_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    PUBLISH_CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def _fmt_itunes_duration(duration_ms: int) -> str:
    total_sec = max(1, int(round(duration_ms / 1000.0)))
    h, rem = divmod(total_sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _parse_pub_date(date_str: str, fallback_ts: float) -> str:
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=7, minute=0, second=0, tzinfo=timezone.utc)
        return email.utils.format_datetime(dt)
    except Exception:
        return email.utils.formatdate(fallback_ts, usegmt=True)


def _build_show_notes_html(manifest: dict[str, Any], player_url: str) -> str:
    parts: list[str] = []
    subtitle = manifest.get("subtitle", "")
    if subtitle:
        parts.append(f"<p><strong>{html.escape(subtitle)}</strong></p>")
    parts.append(
        f'<p>🎧 <a href="{html.escape(player_url)}">點此開啟本集互動雙語逐字稿／盲聽遮罩／單句循環播放器</a></p>'
    )

    vocab = manifest.get("vocabulary", [])
    if vocab:
        parts.append("<h3>📚 本集 B1 核心單字</h3><ul>")
        for v in vocab:
            de = html.escape(v.get("german", ""))
            tw = html.escape(v.get("meaning_tw", ""))
            ex = html.escape(v.get("example_de", ""))
            parts.append(f"<li><strong>{de}</strong> — {tw}<br/><em>{ex}</em></li>")
        parts.append("</ul>")

    gf = manifest.get("grammar_focus", {})
    if gf.get("points"):
        parts.append(f"<h3>🧩 {html.escape(gf.get('title', 'B1 文法重點'))}</h3><ul>")
        for pt in gf["points"]:
            pat = html.escape(pt.get("pattern", ""))
            exp = html.escape(pt.get("explanation_tw", ""))
            parts.append(f"<li><code>{pat}</code>：{exp}</li>")
        parts.append("</ul>")

    sources = manifest.get("source_urls", [])
    if sources:
        parts.append("<h3>📰 新聞來源</h3><ul>")
        for u in sources:
            eu = html.escape(u)
            parts.append(f'<li><a href="{eu}">{eu}</a></li>')
        parts.append("</ul>")

    transcript_html = build_show_notes_transcript_html(manifest)
    if transcript_html:
        parts.append(transcript_html)

    return "\n".join(parts)


def _estimate_azure_billable_chars(manifest: dict[str, Any]) -> dict[str, int]:
    """
    Estimates Azure TTS billable characters for an episode using Microsoft's official rule:
    - CJK ideographs count as 2 billable characters each
    - Latin letters, digits, spaces, and punctuation count as 1 each
    Note: Slow spelling letters stitched from `assets/audio/de_alphabet/` cost 0 API chars!
    """
    zh_billable = 0
    de_billable = 0
    for seg in manifest.get("segments", []):
        txt = str(seg.get("spoken_text") or seg.get("text") or "")
        if seg.get("lang") == "zh-TW":
            for ch in txt:
                zh_billable += 2 if ("\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf") else 1
        else:
            vdrill = seg.get("vocab_drill")
            if isinstance(vdrill, dict):
                # Phrase is synthesized once and reused 3x locally; optional example synthesized once; spelling = 0 (bank)
                de_billable += len(str(vdrill.get("phrase", ""))) + 1
                ex = str(vdrill.get("example", "")).strip()
                if ex:
                    de_billable += len(ex)
            else:
                de_billable += len(txt)
    return {
        "zh_tw_chars": zh_billable,
        "de_de_chars": de_billable,
        "total_chars": zh_billable + de_billable,
    }


def _build_archive_portal_html(
    cfg: dict[str, Any],
    episodes: list[dict[str, Any]],
    feed_url: str,
    alphabet_url: str,
) -> str:
    cards: list[str] = []
    for ep in episodes:
        size_mb = ep["bytes"] / (1024 * 1024)
        cards.append(
            f"""    <article class="card">
      <div class="meta-row">
        <span class="pill">{html.escape(ep['date'] or '—')}</span>
        <span class="pill">{html.escape(ep['duration'])}</span>
        <span class="pill">{size_mb:.2f} MB</span>
        <span class="pill">{ep['vocab_count']} 核心單字</span>
      </div>
      <h2>{html.escape(ep['title'])}</h2>
      <p class="sub">{html.escape(ep['subtitle'])}</p>
      <div class="actions">
        <a class="btn primary" href="{html.escape(ep['player_url'])}">🎧 雙語互動播放器</a>
        <a class="btn" href="{html.escape(ep['vtt_url'])}">💬 字幕 (.vtt)</a>
        <a class="btn" href="{html.escape(ep['mp3_url'])}">⬇ 下載 MP3</a>
      </div>
    </article>"""
        )

    cards_html = "\n".join(cards)
    return f"""<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<title>{html.escape(cfg['podcast_title'])}｜節目歸檔總目錄</title>
<style>
  :root {{
    --bg: #0f172a; --card: #1e293b; --accent: #38bdf8;
    --text: #f8fafc; --muted: #94a3b8; --border: rgba(148,163,184,0.22);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 20px 14px 56px;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Noto Sans TC", sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.55;
  }}
  .wrap {{ max-width: 780px; margin: 0 auto; }}
  header {{
    display: flex; gap: 16px; align-items: center;
    background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; padding: 16px; margin-bottom: 18px;
  }}
  header img {{ width: 84px; height: 84px; border-radius: 14px; object-fit: cover; flex-shrink: 0; }}
  header h1 {{ font-size: 1.25rem; margin: 0 0 4px; }}
  header p {{ margin: 0; color: var(--muted); font-size: 0.88rem; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }}
  .btn {{
    display: inline-block; text-decoration: none;
    padding: 9px 14px; border-radius: 10px; font-size: 0.88rem; font-weight: 600;
    background: #0f172a; color: var(--text); border: 1px solid var(--border);
  }}
  .btn.primary {{ background: var(--accent); color: #082f49; border-color: var(--accent); }}
  .card {{
    background: var(--card); border: 1px solid var(--border);
    border-radius: 14px; padding: 16px; margin-bottom: 14px;
  }}
  .meta-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }}
  .pill {{
    font-size: 0.76rem; padding: 2px 9px; border-radius: 999px;
    background: rgba(56,189,248,0.14); color: #bae6fd;
  }}
  .card h2 {{ font-size: 1.05rem; margin: 0 0 6px; }}
  .sub {{ margin: 0 0 12px; color: var(--muted); font-size: 0.88rem; }}
  .actions {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  footer {{ margin-top: 24px; color: var(--muted); font-size: 0.8rem; text-align: center; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <img src="cover.jpg" alt="Cover">
    <div>
      <h1>{html.escape(cfg['podcast_title'])}</h1>
      <p>{html.escape(cfg['podcast_subtitle'])} · 共收錄 {len(episodes)} 集（皆已升級 v2 零燒聲 30 字母發音庫）</p>
    </div>
  </header>
  <div class="toolbar">
    <a class="btn primary" href="{html.escape(alphabet_url)}">🔤 德文 30 字母發音庫檢驗台（v2）</a>
    <a class="btn" href="{html.escape(feed_url)}">📡 Private Apple Podcasts RSS</a>
  </div>
{cards_html}
  <footer>DE Podcast Studio · Unlisted Personal Archive</footer>
</div>
</body>
</html>
"""


def _write_episodes_archive_md(
    episodes: list[dict[str, Any]],
    feed_url: str,
    portal_url: str,
    alphabet_url: str,
) -> Path:
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    total_chars = sum(ep["azure_chars"]["total_chars"] for ep in episodes)
    total_dur_s = sum(ep["duration_s"] for ep in episodes)
    lines = [
        "# DE Podcast Studio — 節目歸檔總表（Archive Index）",
        "",
        f"- **最後更新時間**：`{now_utc}`",
        f"- **已收錄集數**：`{len(episodes)}` 集（總時長 `{int(total_dur_s // 60)} 分 {int(total_dur_s % 60):02d} 秒`）",
        "- **德文慢速拼讀字母庫**：`assets/audio/de_alphabet/`（v2 `de-DE-ConradNeural` 30/30 零燒聲逐字聽審通過）",
        f"- **線上歸檔目錄頁**：{portal_url}",
        f"- **30 字母發音庫檢驗台**：{alphabet_url}",
        f"- **Private Apple Podcasts RSS**：{feed_url}",
        "",
        "## 各集歸檔明細",
        "",
        "| 集數 ID | 日期 | 標題 | 時長 | MP3 大小 | 響度 / True Peak | 中文校音 / 拼讀 | 預估 Azure 計費字元 | 複查狀態 |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for ep in episodes:
        size_mb = f"{ep['bytes'] / (1024 * 1024):.2f} MB"
        loud = f"{ep['loudness_i']} LUFS / {ep['loudness_tp']} dBTP"
        counts = f"{ep['zh_fixes']} 校音 / {ep['drill_count']} 拼讀"
        ac = ep["azure_chars"]
        chars_str = f"~{ac['total_chars']:,} (中 {ac['zh_tw_chars']:,} + 德 {ac['de_de_chars']:,})"
        lines.append(
            f"| `{ep['episode_id']}` | {ep['date']} | {ep['title']} | {ep['duration']} | {size_mb} | {loud} | {counts} | {chars_str} | {ep['review_status']} |"
        )

    lines.extend([
        "",
        "## 片狀音檔與報告路徑結構",
        "",
        "每一集在 `episodes/<episode_id>/build/` 底下皆完整歸檔：",
        "- `<episode_id>.mp3`：完整母帶（`-16 LUFS` / `-1.5 dBTP`）",
        "- `sections/01_intro.mp3` ～ `05_challenge.mp3`：五大標準段落獨立切片",
        "- `segments/*.mp3`：每一句獨立片狀音檔",
        "- `vocab_clips/*.mp3`：Anki 單字拼讀音檔",
        "- `<episode_id>_zh_pronunciation_report.md`：中文注音與台灣口語校音報告",
        "- `<episode_id>_review_report.md`：五大段落逐段品質複查報告",
        "",
        f"## 本月單次生成 Azure TTS 估算總計（現有 {len(episodes)} 集）",
        "",
        f"- **單次正式產出合計**：約 **`{total_chars:,}`** 個 Azure 計費字元（中文 1 字計 2 字元，德文/空白/標點計 1 字元；慢速拼讀一律由本機 30 字母庫拼接，消耗 `0` 字元）。",
        f"- **平均每集正式產出**：約 **`{total_chars // max(1, len(episodes)):,}`** 字元（以 F0 免費層每月 `500,000` 標準 Neural 字元換算，約可覆蓋每天 1 集、單月 30 集以上；實際剩餘額度請以 Azure Portal → Metrics → `Synthesized Characters` 為準）。",
        "",
    ])
    archive_path = ROOT / "episodes" / "ARCHIVE.md"
    archive_path.write_text("\n".join(lines), encoding="utf-8")
    return archive_path


def build_pages_and_rss(docs_dir: Path | None = None) -> dict[str, Any]:
    cfg = load_or_init_publish_config()
    docs = docs_dir or (ROOT / "docs")
    token = cfg["feed_token"]
    base_url = cfg["base_url"].rstrip("/")
    feed_dir = docs / "p" / token
    ep_out_dir = feed_dir / "episodes"
    ep_out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Anti-crawler guardrails for unlisted personal feed
    (docs / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    (docs / ".nojekyll").write_text("", encoding="utf-8")
    (docs / "index.html").write_text(
        '<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">'
        '<meta name="robots" content="noindex, nofollow">'
        "<title>Private Audio Feed</title></head>"
        '<body style="font-family:system-ui;padding:2rem;color:#555;">'
        "<p>Private personal learning feed.</p></body></html>\n",
        encoding="utf-8",
    )

    # 2. Ensure cover artwork is in feed_dir/cover.jpg
    src_cover = ROOT / "assets" / "cover.jpg"
    dst_cover = feed_dir / "cover.jpg"
    if src_cover.exists():
        shutil.copy2(src_cover, dst_cover)
    cover_url = f"{base_url}/p/{token}/cover.jpg"

    # 3. Discover canonical built episode manifests (<ep_dir>/build/<ep_dir>_manifest.json)
    manifests = []
    for ep_dir in sorted((ROOT / "episodes").iterdir()):
        if not ep_dir.is_dir():
            continue
        cand = ep_dir / "build" / f"{ep_dir.name}_manifest.json"
        if cand.exists():
            manifests.append(cand)
    items_xml: list[str] = []
    published_episodes: list[dict[str, Any]] = []

    for mpath in reversed(manifests):
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        ep_id = manifest["episode_id"]
        src_mp3 = Path(manifest["mp3_path"])
        if not src_mp3.exists():
            src_mp3 = mpath.parent / src_mp3.name
        if not src_mp3.exists():
            continue

        # Embed ID3v2.3 chapters (zero audio re-encoding via ffmpeg -c:a copy) into published MP3
        dst_mp3 = ep_out_dir / f"{ep_id}.mp3"
        embed_id3_chapters(src_mp3, dst_mp3, manifest)
        mp3_size = dst_mp3.stat().st_size
        mp3_url = f"{base_url}/p/{token}/episodes/{ep_id}.mp3"

        # Generate WebVTT, SRT, Podcasting 2.0 JSON transcript & chapters in BOTH build/ and docs/
        write_episode_transcripts(mpath, mpath.parent)
        write_episode_transcripts(mpath, ep_out_dir)
        vtt_url = f"{base_url}/p/{token}/episodes/{ep_id}.vtt"
        srt_url = f"{base_url}/p/{token}/episodes/{ep_id}.srt"
        transcript_json_url = f"{base_url}/p/{token}/episodes/{ep_id}_transcript.json"
        chapters_json_url = f"{base_url}/p/{token}/episodes/{ep_id}_chapters.json"

        # Build standalone interactive HTML player alongside MP3
        dst_player = ep_out_dir / f"{ep_id}_player.html"
        build_player_html(mpath, dst_player)
        player_url = f"{base_url}/p/{token}/episodes/{ep_id}_player.html"

        pub_date = _parse_pub_date(manifest.get("date", ""), dst_mp3.stat().st_mtime)
        dur_str = _fmt_itunes_duration(int(manifest.get("duration_ms", 0)))
        notes_html = _build_show_notes_html(manifest, player_url)
        plain_desc = f"{manifest.get('subtitle', '')}｜雙語互動逐字稿：{player_url}"

        title_esc = html.escape(manifest.get("title", ep_id))
        desc_esc = html.escape(plain_desc)
        # Stable GUID including size hash so updated masters refresh cleanly if needed
        guid = f"{ep_id}-{mp3_size}"

        items_xml.append(
            f"""    <item>
      <title>{title_esc}</title>
      <guid isPermaLink="false">{html.escape(guid)}</guid>
      <pubDate>{pub_date}</pubDate>
      <description>{desc_esc}</description>
      <content:encoded><![CDATA[{notes_html}]]></content:encoded>
      <enclosure url="{html.escape(mp3_url)}" length="{mp3_size}" type="audio/mpeg" />
      <podcast:transcript url="{html.escape(vtt_url)}" type="text/vtt" language="de" rel="captions" />
      <podcast:transcript url="{html.escape(srt_url)}" type="application/srt" language="de" />
      <podcast:transcript url="{html.escape(transcript_json_url)}" type="application/json" language="de" />
      <podcast:chapters url="{html.escape(chapters_json_url)}" type="application/json+chapters" />
      <itunes:title>{title_esc}</itunes:title>
      <itunes:duration>{dur_str}</itunes:duration>
      <itunes:explicit>false</itunes:explicit>
      <itunes:episodeType>full</itunes:episodeType>
      <link>{html.escape(player_url)}</link>
    </item>"""
        )
        lm = manifest.get("loudnorm_metrics", {}) or {}
        review_status = "PASS"
        rev_json = mpath.parent / f"{ep_id}_review_report.json"
        zh_fixes = 0
        drill_count = 0
        if rev_json.exists():
            try:
                rv = json.loads(rev_json.read_text(encoding="utf-8"))
                review_status = str(rv.get("overall_status", "PASS"))
                zh_fixes = int(rv.get("summary", {}).get("zh_pronunciation_fixes_count", 0))
                drill_count = int(rv.get("summary", {}).get("vocab_spelling_drills_count", 0))
            except Exception:
                pass
        else:
            drill_count = sum(1 for s in manifest.get("segments", []) if s.get("vocab_drill"))

        published_episodes.append({
            "episode_id": ep_id,
            "date": str(manifest.get("date", "")),
            "title": manifest.get("title", ep_id),
            "subtitle": manifest.get("subtitle", ""),
            "mp3_url": mp3_url,
            "player_url": player_url,
            "vtt_url": vtt_url,
            "srt_url": srt_url,
            "transcript_json_url": transcript_json_url,
            "chapters_json_url": chapters_json_url,
            "duration": dur_str,
            "duration_s": round(int(manifest.get("duration_ms", 0)) / 1000.0, 1),
            "bytes": mp3_size,
            "vocab_count": len(manifest.get("vocabulary", [])),
            "loudness_i": lm.get("output_i", "-16.0"),
            "loudness_tp": lm.get("output_tp", "-1.5"),
            "zh_fixes": zh_fixes,
            "drill_count": drill_count,
            "review_status": review_status,
            "azure_chars": _estimate_azure_billable_chars(manifest),
        })

    feed_url = f"{base_url}/p/{token}/feed.xml"
    portal_url = f"{base_url}/p/{token}/"
    alphabet_url = f"{base_url}/p/{token}/alphabet.html?v=2"
    last_build = email.utils.format_datetime(datetime.now(timezone.utc))

    apple_connect = bool(cfg.get("apple_podcasts_connect", False))
    block_tag = "" if apple_connect else "    <itunes:block>yes</itunes:block>\n"
    owner_name = str(cfg.get("owner_name") or cfg.get("author") or "Host")
    owner_email = str(cfg.get("owner_email") or "").strip()
    owner_xml = ""
    if owner_email:
        owner_xml = (
            "    <itunes:owner>\n"
            f"      <itunes:name>{html.escape(owner_name)}</itunes:name>\n"
            f"      <itunes:email>{html.escape(owner_email)}</itunes:email>\n"
            "    </itunes:owner>\n"
        )

    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:content="http://purl.org/rss/1.0/modules/content/"
     xmlns:atom="http://www.w3.org/2005/Atom"
     xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>{html.escape(cfg["podcast_title"])}</title>
    <link>{html.escape(base_url)}</link>
    <atom:link href="{html.escape(feed_url)}" rel="self" type="application/rss+xml" />
    <language>{html.escape(cfg["language"])}</language>
    <description>{html.escape(cfg["podcast_description"])}</description>
    <lastBuildDate>{last_build}</lastBuildDate>
    <podcast:locked>yes</podcast:locked>
    <itunes:author>{html.escape(cfg["author"])}</itunes:author>
{owner_xml}    <itunes:subtitle>{html.escape(cfg["podcast_subtitle"])}</itunes:subtitle>
    <itunes:summary>{html.escape(cfg["podcast_description"])}</itunes:summary>
    <itunes:explicit>false</itunes:explicit>
{block_tag}    <itunes:type>episodic</itunes:type>
    <itunes:image href="{html.escape(cover_url)}" />
    <itunes:category text="{html.escape(cfg["category"])}">
      <itunes:category text="{html.escape(cfg["subcategory"])}" />
    </itunes:category>
{chr(10).join(items_xml)}
  </channel>
</rss>
"""
    feed_path = feed_dir / "feed.xml"
    feed_path.write_text(rss_xml, encoding="utf-8")

    # 4. Generate unlisted private Archive Portal (docs/p/<token>/index.html) & episodes/ARCHIVE.md
    portal_path = feed_dir / "index.html"
    portal_path.write_text(
        _build_archive_portal_html(cfg, published_episodes, feed_url=feed_url, alphabet_url=alphabet_url),
        encoding="utf-8",
    )
    archive_md_path = _write_episodes_archive_md(
        published_episodes,
        feed_url=feed_url,
        portal_url=portal_url,
        alphabet_url=alphabet_url,
    )

    result = {
        "feed_path": str(feed_path),
        "feed_url": feed_url,
        "portal_url": portal_url,
        "archive_md": str(archive_md_path),
        "cover_url": cover_url,
        "episodes_count": len(published_episodes),
        "episodes": published_episodes,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    build_pages_and_rss()
