#!/usr/bin/env python3
"""
Subtitle, Transcript & Chapter Generator for DE Podcast Studio (A2 -> B1).

From any mastered episode manifest (`episodes/<ep>/build/<ep>_manifest.json`), generates:
  1. WebVTT (`<ep>.vtt`) — Podcasting 2.0 & Apple Podcasts Connect standard with `<v Speaker>` tags
     and bilingual German + Traditional Chinese subtitles (including slow spelling cues).
  2. SubRip (`<ep>.srt`) — Universal subtitle format.
  3. PodcastIndex JSON Transcript (`<ep>_transcript.json`) — Supported natively by Pocket Casts,
     Podverse, Fountain, and other Podcasting 2.0 apps (including on private RSS feeds!).
  4. Podcasting 2.0 JSON Chapters (`<ep>_chapters.json`) — 5 canonical episode sections.
  5. Embedded MP3 ID3v2.3 Chapters (`CHAP` frames via `ffmpeg -c copy`, zero audio re-encoding) —
     Native chapter scrubbing directly inside Apple Podcasts even on private RSS feeds!
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

SPEAKER_NAMES: dict[str, str] = {
    "host_tw": "小安",
    "host_de": "Lukas",
}


def _fmt_vtt_ts(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d}.{milli:03d}"


def _fmt_srt_ts(ms: int) -> str:
    return _fmt_vtt_ts(ms).replace(".", ",")


def _fmt_mmss(ms: int) -> str:
    total_s = max(0, int(round(ms / 1000.0)))
    m, s = divmod(total_s, 60)
    return f"{m:02d}:{s:02d}"


def _build_cue_text(seg: dict[str, Any]) -> tuple[str, str]:
    """
    Formats a single subtitle/transcript cue as one unified speaker utterance:
    - zh-TW: original Traditional Chinese text
    - de-DE: German text + inline parenthetical Taiwanese Chinese translation
             (and slow spelling bracket for vocab_drill), all kept inside one
             `<v Lukas>...</v>` span so Apple Podcasts & Pocket Casts never drop translations.
    """
    speaker = SPEAKER_NAMES.get(str(seg.get("speaker", "")), str(seg.get("speaker", "Host")))
    text = str(seg.get("text", "")).strip()
    if not text:
        return speaker, ""

    if seg.get("lang") != "de-DE":
        return speaker, text

    parts: list[str] = [text]
    trans = str(seg.get("translation_zh", "")).strip()
    if trans:
        parts.append(f"（{trans}）")

    vdrill = seg.get("vocab_drill")
    if isinstance(vdrill, dict) and vdrill.get("display_spelling"):
        parts.append(f"［拼讀：{vdrill['display_spelling']}］")

    return speaker, " ".join(parts)


def _extract_cues(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    cues: list[dict[str, Any]] = []
    segs = manifest.get("segments", []) or []
    prev_end = 0
    for idx, seg in enumerate(segs):
        start_ms = max(prev_end, int(seg.get("start_ms", 0)))
        end_ms = max(start_ms + 200, int(seg.get("end_ms", start_ms + 500)))
        # Ensure strictly non-overlapping with next segment start
        if idx + 1 < len(segs):
            next_start = int(segs[idx + 1].get("start_ms", end_ms))
            if end_ms > next_start and next_start > start_ms + 100:
                end_ms = next_start
        speaker, body = _build_cue_text(seg)
        if not body:
            continue
        cues.append({
            "id": seg.get("id", f"c{idx+1}"),
            "section": seg.get("section", ""),
            "speaker": speaker,
            "lang": seg.get("lang", ""),
            "start_ms": start_ms,
            "end_ms": end_ms,
            "body": body,
        })
        prev_end = end_ms
    return cues


def _extract_chapters(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    total_ms = int(manifest.get("duration_ms", 0))
    slices = manifest.get("section_slices", []) or []
    chapters: list[dict[str, Any]] = []
    for i, sl in enumerate(slices):
        start_ms = int(sl.get("start_ms", 0))
        if i == 0:
            start_ms = 0
        # Avoid negative or backwards starts relative to previous chapter
        if chapters and start_ms <= chapters[-1]["start_ms"]:
            start_ms = chapters[-1]["start_ms"] + 1000
        end_ms = int(sl.get("end_ms", total_ms))
        chapters.append({
            "section": sl.get("section", ""),
            "title": str(sl.get("title", sl.get("section", f"Chapter {i+1}"))),
            "start_ms": start_ms,
            "end_ms": end_ms,
        })
    # Normalize contiguous chapter end_ms so ID3 CHAP frames span cleanly end-to-end
    for i in range(len(chapters)):
        if i + 1 < len(chapters):
            chapters[i]["end_ms"] = chapters[i + 1]["start_ms"]
        elif total_ms > chapters[i]["start_ms"]:
            chapters[i]["end_ms"] = total_ms
    return chapters


def generate_vtt(manifest: dict[str, Any]) -> str:
    cues = _extract_cues(manifest)
    out = ["WEBVTT", ""]
    for cue in cues:
        start_s = _fmt_vtt_ts(cue["start_ms"])
        end_s = _fmt_vtt_ts(cue["end_ms"])
        out.append(f"{start_s} --> {end_s}")
        out.append(f"<v {cue['speaker']}>{cue['body']}</v>")
        out.append("")
    return "\n".join(out)


def generate_srt(manifest: dict[str, Any]) -> str:
    cues = _extract_cues(manifest)
    out: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        start_s = _fmt_srt_ts(cue["start_ms"])
        end_s = _fmt_srt_ts(cue["end_ms"])
        out.append(str(idx))
        out.append(f"{start_s} --> {end_s}")
        out.append(f"{cue['speaker']}：{cue['body']}")
        out.append("")
    return "\n".join(out)


def generate_podcastindex_json(manifest: dict[str, Any]) -> dict[str, Any]:
    cues = _extract_cues(manifest)
    return {
        "version": "1.0.0",
        "segments": [
            {
                "speaker": cue["speaker"],
                "startTime": round(cue["start_ms"] / 1000.0, 3),
                "endTime": round(cue["end_ms"] / 1000.0, 3),
                "body": cue["body"],
            }
            for cue in cues
        ],
    }


def generate_chapters_json(manifest: dict[str, Any]) -> dict[str, Any]:
    chapters = _extract_chapters(manifest)
    return {
        "version": "1.2.0",
        "chapters": [
            {
                "startTime": round(ch["start_ms"] / 1000.0, 3),
                "title": ch["title"],
            }
            for ch in chapters
        ],
    }


def build_show_notes_transcript_html(manifest: dict[str, Any]) -> str:
    """
    Renders clickable MM:SS chapter jumps + full timestamped bilingual transcript HTML
    for Apple Podcasts Show Notes (<content:encoded>). Apple Podcasts turns MM:SS timestamps
    into native tap-to-jump links even for private RSS feeds!
    """
    import html as html_lib

    chapters = _extract_chapters(manifest)
    cues = _extract_cues(manifest)
    parts: list[str] = []

    if chapters:
        parts.append("<h3>🧭 章節跳轉（點擊時間直接跳段）</h3><ul>")
        for ch in chapters:
            ts = _fmt_mmss(ch["start_ms"])
            parts.append(f"<li><strong>{ts}</strong> {html_lib.escape(ch['title'])}</li>")
        parts.append("</ul>")

    if cues:
        parts.append("<h3>📝 雙語時間軸逐字稿（點擊時間軸跳句）</h3>")
        for cue in cues:
            ts = _fmt_mmss(cue["start_ms"])
            sp = html_lib.escape(cue["speaker"])
            body = html_lib.escape(cue["body"])
            parts.append(f"<p><strong>{ts} [{sp}]</strong> {body}</p>")

    return "\n".join(parts)


def _escape_ffmeta(val: str) -> str:
    return (
        val.replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace(";", "\\;")
        .replace("#", "\\#")
        .replace("\n", " ")
    )


def embed_id3_chapters(src_mp3: Path, dst_mp3: Path, manifest: dict[str, Any]) -> Path:
    """
    Copies MP3 stream bit-for-bit (`-c:a copy`, zero re-encoding) while embedding
    standard ID3v2.3 chapter frames (`CHAP`) + episode title/artist tags so Apple Podcasts
    and other players display native chapter scrubbing even on private RSS feeds.
    """
    chapters = _extract_chapters(manifest)
    meta_lines = [
        ";FFMETADATA1",
        f"title={_escape_ffmeta(str(manifest.get('title', manifest.get('episode_id', ''))))}",
        "artist=小安 & Lukas",
        "album=小安 & Lukas｜日常德文 A2→B1",
    ]
    for ch in chapters:
        meta_lines.extend([
            "",
            "[CHAPTER]",
            "TIMEBASE=1/1000",
            f"START={int(ch['start_ms'])}",
            f"END={int(ch['end_ms'])}",
            f"title={_escape_ffmeta(ch['title'])}",
        ])

    dst_mp3.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".ffmeta", encoding="utf-8", delete=False) as tf:
        tf.write("\n".join(meta_lines) + "\n")
        meta_path = Path(tf.name)

    tmp_out = dst_mp3.with_suffix(".chap.tmp.mp3")
    try:
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(src_mp3),
            "-i", str(meta_path),
            "-map", "0:a",
            "-map_metadata", "1",
            "-map_chapters", "1",
            "-c:a", "copy",
            "-id3v2_version", "3",
            str(tmp_out),
        ]
        subprocess.run(cmd, check=True)
        tmp_out.replace(dst_mp3)
    finally:
        meta_path.unlink(missing_ok=True)
        if tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
    return dst_mp3


def write_episode_transcripts(
    manifest_path: Path,
    out_dir: Path,
) -> dict[str, Path]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ep_id = manifest["episode_id"]
    out_dir.mkdir(parents=True, exist_ok=True)

    vtt_path = out_dir / f"{ep_id}.vtt"
    srt_path = out_dir / f"{ep_id}.srt"
    json_path = out_dir / f"{ep_id}_transcript.json"
    chap_path = out_dir / f"{ep_id}_chapters.json"

    vtt_path.write_text(generate_vtt(manifest), encoding="utf-8")
    srt_path.write_text(generate_srt(manifest), encoding="utf-8")
    json_path.write_text(
        json.dumps(generate_podcastindex_json(manifest), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    chap_path.write_text(
        json.dumps(generate_chapters_json(manifest), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "vtt": vtt_path,
        "srt": srt_path,
        "json": json_path,
        "chapters": chap_path,
    }


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python3 build_transcripts.py <manifest.json> [out_dir]")
        raise SystemExit(1)
    mp = Path(sys.argv[1]).resolve()
    od = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else mp.parent
    paths = write_episode_transcripts(mp, od)
    for k, p in paths.items():
        print(f"  [{k:8s}] {p} ({p.stat().st_size:,} bytes)")
