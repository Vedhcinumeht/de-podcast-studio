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

    return "\n".join(parts)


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

        # Copy MP3 into GitHub Pages unlisted directory
        dst_mp3 = ep_out_dir / f"{ep_id}.mp3"
        shutil.copy2(src_mp3, dst_mp3)
        mp3_size = dst_mp3.stat().st_size
        mp3_url = f"{base_url}/p/{token}/episodes/{ep_id}.mp3"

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
      <itunes:title>{title_esc}</itunes:title>
      <itunes:duration>{dur_str}</itunes:duration>
      <itunes:explicit>false</itunes:explicit>
      <itunes:episodeType>full</itunes:episodeType>
      <link>{html.escape(player_url)}</link>
    </item>"""
        )
        published_episodes.append({
            "episode_id": ep_id,
            "title": manifest.get("title", ep_id),
            "mp3_url": mp3_url,
            "player_url": player_url,
            "duration": dur_str,
            "bytes": mp3_size,
        })

    feed_url = f"{base_url}/p/{token}/feed.xml"
    last_build = email.utils.format_datetime(datetime.now(timezone.utc))

    rss_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:content="http://purl.org/rss/1.0/modules/content/"
     xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{html.escape(cfg["podcast_title"])}</title>
    <link>{html.escape(base_url)}</link>
    <atom:link href="{html.escape(feed_url)}" rel="self" type="application/rss+xml" />
    <language>{html.escape(cfg["language"])}</language>
    <description>{html.escape(cfg["podcast_description"])}</description>
    <lastBuildDate>{last_build}</lastBuildDate>
    <itunes:author>{html.escape(cfg["author"])}</itunes:author>
    <itunes:subtitle>{html.escape(cfg["podcast_subtitle"])}</itunes:subtitle>
    <itunes:summary>{html.escape(cfg["podcast_description"])}</itunes:summary>
    <itunes:explicit>false</itunes:explicit>
    <itunes:block>yes</itunes:block>
    <itunes:type>episodic</itunes:type>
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

    result = {
        "feed_path": str(feed_path),
        "feed_url": feed_url,
        "cover_url": cover_url,
        "episodes_count": len(published_episodes),
        "episodes": published_episodes,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    build_pages_and_rss()
