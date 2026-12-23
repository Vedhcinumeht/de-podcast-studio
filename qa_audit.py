"""
Automated Broadcast Audio QA Auditor for German Podcast Pipeline.
Measures per-speaker loudness balance, speaking pace (vocab_drill aware), clipping,
spelling inter-letter pause verification, ID3 chapters, and verifies committed section/segment slices.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any

from mutagen.id3 import ID3
from pydub import AudioSegment


def audit_episode(manifest_path: Path) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    build_dir = manifest_path.parent
    mp3_path = Path(manifest["mp3_path"])
    if not mp3_path.exists():
        mp3_path = build_dir / mp3_path.name
    full_audio = AudioSegment.from_mp3(str(mp3_path))

    zh_rms: list[float] = []
    de_rms: list[float] = []
    anomalies: list[str] = []
    spelling_drills_checked = 0
    zh_fixes_count = 0

    for seg in manifest["segments"]:
        s_ms, e_ms = int(seg["start_ms"]), int(seg["end_ms"])
        chunk = full_audio[s_ms:e_ms]
        dur_s = len(chunk) / 1000.0
        dbfs = chunk.dBFS

        if dur_s < 0.35:
            anomalies.append(f"{seg['id']}: unusually short clip ({dur_s:.2f}s) -> {seg['text']!r}")
        if chunk.max_dBFS > -0.3:
            anomalies.append(f"{seg['id']}: near-clipping peak ({chunk.max_dBFS:.2f} dBFS)")

        if seg["lang"] == "zh-TW":
            zh_rms.append(dbfs)
            zh_fixes_count += len(seg.get("pronunciation_fixes", []) or [])
            cps = len(seg["text"]) / max(dur_s, 0.1)
            if cps > 7.5 or cps < 2.2:
                anomalies.append(f"{seg['id']}: zh-TW pace anomaly ({cps:.1f} chars/s)")
        else:
            de_rms.append(dbfs)
            vdrill = seg.get("vocab_drill")
            if vdrill:
                spelling_drills_checked += 1
                gap_audit = vdrill.get("acoustic_gap_audit", {}) or {}
                if not gap_audit.get("meets_300ms_floor", False):
                    anomalies.append(
                        f"{seg['id']}: vocab_drill spelling gap < 300ms (min={gap_audit.get('min_gap_ms', 0)}ms)"
                    )
            else:
                wps = len(seg["text"].split()) / max(dur_s, 0.1)
                if wps > 4.2 or wps < 0.55:
                    anomalies.append(f"{seg['id']}: de-DE pace anomaly ({wps:.1f} words/s)")

    zh_mean = statistics.mean(zh_rms) if zh_rms else 0.0
    de_mean = statistics.mean(de_rms) if de_rms else 0.0
    speaker_delta_db = abs(zh_mean - de_mean)
    if speaker_delta_db > 1.5:
        anomalies.append(f"Speaker loudness imbalance: zh-TW={zh_mean:.1f} dBFS vs de-DE={de_mean:.1f} dBFS")

    # Verify ID3 chapters
    tags = ID3(str(mp3_path))
    chap_frames = [k for k in tags.keys() if k.startswith("CHAP:")]

    # Collect committed section slices (or fall back to exporting audit_slices for legacy manifests)
    section_slice_paths: list[str] = []
    for sl in manifest.get("section_slices", []):
        p = build_dir / sl["slice_path"]
        if p.exists():
            section_slice_paths.append(str(p))
        else:
            anomalies.append(f"Missing committed section slice: {sl['slice_path']}")

    if not section_slice_paths:
        slices_dir = mp3_path.parent / "audit_slices"
        slices_dir.mkdir(exist_ok=True)
        chapters = manifest.get("chapters", [])
        for i, ch in enumerate(chapters):
            start_ms = 0 if i == 0 else max(0, int(ch["start_ms"]) - 1200)
            end_ms = int(chapters[i + 1]["start_ms"]) if i + 1 < len(chapters) else len(full_audio)
            sp = slices_dir / f"part{i+1}_{ch['section']}.mp3"
            full_audio[start_ms:end_ms].export(str(sp), format="mp3", bitrate="96k")
            section_slice_paths.append(str(sp))

    seg_clips_existing = sum(
        1 for seg in manifest["segments"]
        if seg.get("segment_clip") and (build_dir / seg["segment_clip"]).exists()
    )

    report = {
        "episode_id": manifest["episode_id"],
        "duration_s": round(len(full_audio) / 1000.0, 2),
        "file_size_kb": round(mp3_path.stat().st_size / 1024.0, 1),
        "overall_dbfs": round(full_audio.dBFS, 2),
        "overall_peak_dbfs": round(full_audio.max_dBFS, 2),
        "zh_tw_mean_dbfs": round(zh_mean, 2),
        "de_de_mean_dbfs": round(de_mean, 2),
        "speaker_delta_db": round(speaker_delta_db, 2),
        "id3_chapters_count": len(chap_frames),
        "spelling_drills_checked": spelling_drills_checked,
        "zh_pronunciation_fixes_count": zh_fixes_count,
        "segment_clips_verified": f"{seg_clips_existing}/{len(manifest['segments'])}",
        "loudnorm": manifest.get("loudnorm_metrics", {}),
        "anomalies": anomalies,
        "section_slices": section_slice_paths,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python qa_audit.py <manifest.json>")
        sys.exit(2)
    audit_episode(Path(sys.argv[1]).resolve())
