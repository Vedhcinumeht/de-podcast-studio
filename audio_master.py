"""
Broadcast-Grade Podcast Audio Mastering & Packaging Engine.
- Trims unstable TTS head/tail silences cleanly (avoiding choppy cuts with safety padding)
- Applies vocal broadcast EQ + gentle compression + per-speaker loudness matching (-16 LUFS)
- Mixes acoustic intro/outro jingles (with smooth ducking) and section transition chimes
- Exports individual per-segment clips (build/segments/*.mp3) AND mastered per-section slices
  (build/sections/01_intro.mp3 .. 05_challenge.mp3) directly into the repository for review & reuse
- Records millisecond-accurate timestamps, Chinese pronunciation audit metadata, and German
  vocab_drill spelling audit metadata for synced transcript UI, ID3 chapters & review_loop.py
- Exports standalone vocab audio clips + Anki TSV deck
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from mutagen.id3 import CHAP, CTOC, ID3, TIT2, TPE1, TALB, CTOCFlags
from pydub import AudioSegment
from pydub.silence import detect_leading_silence

from linter import load_blueprint
from sound_design import ensure_all_assets


SECTION_TITLES = {
    "intro": "1. 開場暖身",
    "story_slow": "2. 今日新聞實況（慢速逐句）",
    "breakdown": "3. 焦點對談與單字拆解",
    "story_normal": "4. 完整回顧（自然清楚語速）",
    "challenge": "5. 互動問答與道別",
    "outro": "6. 道別 Outro",
}


def _trim_silence(seg: AudioSegment, thresh_db: float = -42.0, pad_start_ms: int = 70, pad_end_ms: int = 110) -> AudioSegment:
    """Safely trims leading/trailing silence while preserving generous natural vocal breath attack & decay."""
    if len(seg) < 120:
        return seg
    start_trim = max(0, detect_leading_silence(seg, silence_threshold=thresh_db, chunk_size=10) - pad_start_ms)
    end_trim = max(0, detect_leading_silence(seg.reverse(), silence_threshold=thresh_db, chunk_size=10) - pad_end_ms)
    if start_trim + end_trim >= len(seg) - 60:
        return seg
    trimmed = seg[start_trim : len(seg) - end_trim]
    return trimmed.fade_in(12).fade_out(18)


def _match_rms(seg: AudioSegment, target_dbfs: float = -18.5, mood: str = "chat") -> AudioSegment:
    """Balances hosts cleanly while preserving intentional emotional dynamics (excited louder, warm/aside softer)."""
    if seg.dBFS == float("-inf") or len(seg) < 80:
        return seg
    mood_offset = {
        "shocked": 1.3,
        "excited": 1.0,
        "story_amazed": 0.8,
        "aside": -1.5,
        "warm": -0.6,
        "story_ironic": -0.5,
    }.get(mood, 0.0)
    delta = max(-10.0, min(10.0, (target_dbfs + mood_offset) - seg.dBFS))
    return seg.apply_gain(delta)


def _master_with_ffmpeg(raw_wav: Path, final_mp3: Path, bitrate: str = "96k") -> dict[str, Any]:
    """
    Runs broadcast mastering via ffmpeg:
    - High-pass filter 75Hz (removes sub-bass rumble)
    - Gentle vocal presence polish (+1.4dB @ 3.2kHz, -1.0dB @ 300Hz mud trim)
    - Light dynamic compressor (1.7:1) so emotional loudness arcs stay expressive
    - EBU R128 loudness normalization to -16 LUFS, -1.5 dBTP true peak
    """
    filter_chain = (
        "highpass=f=75,"
        "equalizer=f=300:t=q:w=1.2:g=-1.0,"
        "equalizer=f=3200:t=q:w=1.4:g=1.4,"
        "acompressor=threshold=-21dB:ratio=1.7:attack=18:release=150:makeup=1.1,"
        "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner",
        "-i", str(raw_wav),
        "-af", filter_chain,
        "-ar", "44100",
        "-ac", "2",
        "-b:a", bitrate,
        "-codec:a", "libmp3lame",
        str(final_mp3),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    stderr = res.stderr
    metrics: dict[str, Any] = {}
    idx = stderr.rfind("{")
    if idx != -1:
        try:
            metrics = json.loads(stderr[idx : stderr.rfind("}") + 1])
        except json.JSONDecodeError:
            pass
    return metrics


def _write_id3_chapters(mp3_path: Path, title: str, chapters: list[dict[str, Any]], total_ms: int) -> None:
    """Embeds podcast metadata + clickable ID3v2.3 chapter markers into MP3."""
    try:
        tags = ID3(str(mp3_path))
    except Exception:
        tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text="小安 & Lukas｜日常德文閒聊"))
    tags.add(TALB(encoding=3, text="台灣人 A2→B1 日常德文 Podcast"))

    child_ids = []
    for i, ch in enumerate(chapters):
        cid = f"chp{i}"
        child_ids.append(cid)
        end_ms = chapters[i + 1]["start_ms"] if i + 1 < len(chapters) else total_ms
        tags.add(
            CHAP(
                element_id=cid,
                start_time=int(ch["start_ms"]),
                end_time=int(max(ch["start_ms"] + 100, end_ms)),
                sub_frames=[TIT2(encoding=3, text=ch["title"])],
            )
        )
    if child_ids:
        tags.add(
            CTOC(
                element_id="toc",
                flags=CTOCFlags.TOP_LEVEL | CTOCFlags.ORDERED,
                child_element_ids=child_ids,
                sub_frames=[TIT2(encoding=3, text="Chapters")],
            )
        )
    tags.save(str(mp3_path), v2_version=3)


def _clear_mp3_dir(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("*.mp3"):
        old.unlink(missing_ok=True)


def master_episode(
    script_data: dict[str, Any],
    synthesized_segments: list[dict[str, Any]],
    output_dir: Path,
    assets_dir: Path,
    bitrate: str = "96k",
) -> dict[str, Any]:
    """Assembles, masters, slices (per-section & per-segment), tags, and packages a complete podcast episode."""
    output_dir.mkdir(parents=True, exist_ok=True)
    assets = ensure_all_assets(assets_dir)
    bp = load_blueprint()
    bp_section_map = {s["id"]: s for s in (bp.get("sections") or [])}

    intro_music = AudioSegment.from_wav(str(assets["intro"])).set_frame_rate(44100).set_channels(2)
    outro_music = AudioSegment.from_wav(str(assets["outro"])).set_frame_rate(44100).set_channels(2)
    chimes = {
        k: AudioSegment.from_wav(str(assets[k])).set_frame_rate(44100).set_channels(2)
        for k in ("story_slow", "breakdown", "story_normal", "challenge", "shadow_tap")
    }

    timeline = AudioSegment.silent(duration=3400, frame_rate=44100).set_channels(2)
    timeline = timeline.overlay(intro_music[:3400], position=0)
    intro_tail = intro_music[3400:].apply_gain(-7.5)

    timeline_records: list[dict[str, Any]] = []
    chapters: list[dict[str, Any]] = []
    current_section: str | None = None
    section_counter = 0

    vocab_clips_dir = output_dir / "vocab_clips"
    segments_dir = output_dir / "segments"
    sections_dir = output_dir / "sections"
    _clear_mp3_dir(vocab_clips_dir)
    _clear_mp3_dir(segments_dir)
    _clear_mp3_dir(sections_dir)

    first_voice_pos = len(timeline)

    for i, seg in enumerate(synthesized_segments):
        section = seg.get("section", "main")
        if section != current_section:
            section_counter += 1
            if current_section is not None and section in chimes:
                timeline += AudioSegment.silent(duration=380, frame_rate=44100).set_channels(2)
                timeline += chimes[section]
                timeline += AudioSegment.silent(duration=380, frame_rate=44100).set_channels(2)
            elif current_section is not None:
                timeline += AudioSegment.silent(duration=520, frame_rate=44100).set_channels(2)
            custom_titles = script_data.get("section_titles", {}) or {}
            bp_sec = bp_section_map.get(section, {})
            default_title = bp_sec.get("default_title") or SECTION_TITLES.get(section, section)
            chapters.append({
                "order": int(bp_sec.get("order", section_counter)),
                "section": section,
                "title": custom_titles.get(section) or default_title,
                "start_ms": len(timeline),
                "slice_filename": bp_sec.get("slice_filename") or f"{section_counter:02d}_{section}.mp3",
            })
            current_section = section

        clip = AudioSegment.from_mp3(seg["audio_path"]).set_frame_rate(44100).set_channels(2)
        clip = _trim_silence(clip)
        target_db = -18.5 if seg["lang"] == "de-DE" else -19.0
        clip = _match_rms(clip, target_dbfs=target_db, mood=seg.get("mood", "chat"))

        # Persist every individual segment clip as a clean piece inside build/segments/
        bp_order = int(bp_section_map.get(section, {}).get("order", section_counter))
        seg_clip_name = f"{bp_order:02d}_{section}__{seg['id']}_{seg['speaker']}.mp3"
        seg_clip_out = segments_dir / seg_clip_name
        clip.set_channels(1).export(str(seg_clip_out), format="mp3", bitrate="64k")

        start_ms = len(timeline)
        timeline += clip
        end_ms = len(timeline)

        if seg.get("anki_clip_name"):
            clip_out = vocab_clips_dir / f"{seg['anki_clip_name']}.mp3"
            clip.export(str(clip_out), format="mp3", bitrate="96k")

        if seg.get("shadowing_hint"):
            timeline += AudioSegment.silent(duration=140, frame_rate=44100).set_channels(2)
            timeline += chimes["shadow_tap"]

        # Enforce calm A2->B1 learner breathing & thinking pauses:
        # - After EVERY German sentence (non-shadowing): minimum 1100ms (+1s processing time!)
        # - Speaker switch (zh-TW <-> de-DE): minimum 1000ms (1150ms after German) so hosts NEVER feel rushed!
        # - Consecutive same-speaker sentences: minimum 750ms calm breath (1100ms for German sentences)
        next_seg = synthesized_segments[i + 1] if i + 1 < len(synthesized_segments) else None
        is_speaker_switch = (
            next_seg is not None
            and next_seg.get("section") == section
            and next_seg.get("speaker") != seg.get("speaker")
        )
        is_german = seg["lang"] == "de-DE"
        default_pause = 1150 if is_german else (1000 if is_speaker_switch else 800)
        raw_pause = int(seg.get("pause_after_ms", default_pause))

        if next_seg is None:
            pause_ms = max(250, raw_pause)
        elif seg.get("shadowing_hint"):
            pause_ms = max(2400, raw_pause)
        elif is_german and is_speaker_switch:
            pause_ms = max(1150, raw_pause)
        elif is_german:
            pause_ms = max(1100, raw_pause)
        elif is_speaker_switch:
            pause_ms = max(1000, raw_pause)
        else:
            pause_ms = max(750, raw_pause)

        timeline += AudioSegment.silent(duration=pause_ms, frame_rate=44100).set_channels(2)

        rec: dict[str, Any] = {
            "id": seg["id"],
            "section": section,
            "speaker": seg["speaker"],
            "lang": seg["lang"],
            "mood": seg.get("mood", "chat"),
            "text": seg["text"],
            "translation_zh": seg.get("translation_zh", ""),
            "rate": seg.get("rate", 1.0),
            "shadowing_hint": bool(seg.get("shadowing_hint", False)),
            "start_ms": start_ms,
            "end_ms": end_ms,
            "pause_after_actual_ms": pause_ms,
            "segment_clip": f"segments/{seg_clip_name}",
        }
        if seg.get("anki_clip_name"):
            rec["anki_clip_name"] = seg["anki_clip_name"]
        if seg.get("spoken_text") and (seg["lang"] == "zh-TW" or seg["spoken_text"] != seg["text"]):
            rec["spoken_text"] = seg["spoken_text"]
        if seg.get("zh_reading"):
            rec["zh_reading"] = seg["zh_reading"]
        if seg.get("pronunciation_fixes"):
            rec["pronunciation_fixes"] = seg["pronunciation_fixes"]
        if seg.get("vocab_drill_meta"):
            # Store portable metadata without host-specific temp cache path
            vmeta = dict(seg["vocab_drill_meta"])
            vmeta.pop("spelling_audio_path", None)
            rec["vocab_drill"] = vmeta
        timeline_records.append(rec)

    # Overlay intro tail gently under the opening words
    timeline = timeline.overlay(intro_tail, position=first_voice_pos)

    # Give final "Tschüss!" a clean breath before swelling in warm outro jingle
    outro_start = len(timeline) - 100
    timeline += AudioSegment.silent(duration=len(outro_music) + 120, frame_rate=44100).set_channels(2)
    timeline = timeline.overlay(outro_music, position=max(0, outro_start))

    ep_slug = script_data.get("episode_id", "episode_001")
    raw_wav = output_dir / f"{ep_slug}_raw.wav"
    final_mp3 = output_dir / f"{ep_slug}.mp3"
    timeline.export(str(raw_wav), format="wav")

    loudnorm_metrics = _master_with_ffmpeg(raw_wav, final_mp3, bitrate=bitrate)
    _write_id3_chapters(final_mp3, script_data.get("title", ep_slug), chapters, len(timeline))

    # Remove huge raw wav to keep workspace clean
    raw_wav.unlink(missing_ok=True)

    # Export canonical per-section mastered audio slices into build/sections/ (committed to repo!)
    mastered_audio = AudioSegment.from_mp3(str(final_mp3))
    section_slices: list[dict[str, Any]] = []
    for idx, ch in enumerate(chapters):
        slice_start = 0 if idx == 0 else max(0, int(ch["start_ms"]) - 600)
        slice_end = int(chapters[idx + 1]["start_ms"]) if idx + 1 < len(chapters) else len(mastered_audio)
        slice_fname = ch["slice_filename"]
        slice_path = sections_dir / slice_fname
        sec_audio = mastered_audio[slice_start:slice_end]
        sec_audio.export(str(slice_path), format="mp3", bitrate=bitrate)
        rel_slice = f"sections/{slice_fname}"
        ch["end_ms"] = slice_end
        ch["duration_ms"] = len(sec_audio)
        ch["slice_path"] = rel_slice
        section_slices.append({
            "order": ch["order"],
            "section": ch["section"],
            "title": ch["title"],
            "slice_path": rel_slice,
            "start_ms": slice_start,
            "end_ms": slice_end,
            "duration_ms": len(sec_audio),
            "size_kb": round(slice_path.stat().st_size / 1024.0, 1),
        })

    # Export Anki TSV deck
    anki_path = output_dir / f"{ep_slug}_anki.tsv"
    vocab_list = script_data.get("vocabulary", [])
    with open(anki_path, "w", encoding="utf-8") as f:
        for v in vocab_list:
            front = f"{v['german']}<br><small>{v.get('ipa', '')}</small>"
            back = f"<b>{v['meaning_tw']}</b><br>{v.get('example_de', '')}<br><small>{v.get('example_tw', '')}</small>"
            audio_tag = f"[sound:{v['anki_clip_name']}.mp3]" if v.get("anki_clip_name") else ""
            tags = "de_b1_podcast " + ep_slug
            f.write(f"{front}\t{back}\t{audio_tag}\t{tags}\n")

    manifest = {
        "episode_id": ep_slug,
        "blueprint_version": bp.get("version", "2.0"),
        "title": script_data.get("title", ""),
        "subtitle": script_data.get("subtitle", ""),
        "level": script_data.get("level", "A2 → B1"),
        "date": script_data.get("date", ""),
        "source_urls": script_data.get("source_urls", []),
        "duration_ms": len(timeline),
        "mp3_path": final_mp3.name,
        "anki_tsv_path": anki_path.name,
        "chapters": chapters,
        "section_slices": section_slices,
        "segments": timeline_records,
        "vocabulary": vocab_list,
        "grammar_focus": script_data.get("grammar_focus", {}),
        "loudnorm_metrics": loudnorm_metrics,
    }
    manifest_path = output_dir / f"{ep_slug}_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
