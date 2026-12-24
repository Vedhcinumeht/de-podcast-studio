#!/usr/bin/env python3
"""
Per-Section Podcast Quality Review Loop & Gate Engine (DE Podcast Studio A2 -> B1).

Evaluates EVERY canonical episode section (01_intro .. 05_challenge) independently across:
  1. Canonical Blueprint Conformance (config/episode_blueprint.yaml)
  2. Chinese Pronunciation & Colloquial Tone-Sandhi Audit (zh_pronunciation.py)
  3. German Pronunciation & Slow Spelling Drill Acoustic Verification (>= 300ms/letter, Umlaut/scharfes S)
  4. A2 -> B1 Pedagogical Scaffolding & Cognitive Load Guardrails
  5. Per-Section & Per-Segment Piece Audio Integrity & Loudness Balance

Outputs:
  - build/<episode_id>_review_report.json  (machine-readable per-section gate results)
  - build/<episode_id>_review_report.md    (per-section review sheet with explicit pronunciation
                                            & pedagogy listening checklists for each section MP3)
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any

import yaml
from pydub import AudioSegment

from de_spelling import resolve_alphabet_bank_dir, verify_alphabet_bank
from linter import lint_script, load_blueprint, load_lexicon
from zh_pronunciation import resolve_zh_pronunciation


ROOT = Path(__file__).parent


def load_review_checklist(path: Path | None = None) -> dict[str, Any]:
    p = path or (ROOT / "config" / "review_checklist.yaml")
    if not p.exists():
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _resolve_build_file(build_dir: Path, ref: str) -> Path:
    p = Path(ref)
    if p.exists():
        return p
    return build_dir / p.name if not ref.startswith(("sections/", "segments/", "vocab_clips/")) else build_dir / ref


def review_episode(
    manifest_path: Path,
    script_path: Path | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    build_dir = manifest_path.parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ep_id = manifest["episode_id"]

    if script_path is None:
        cand = build_dir.parent / "script.json"
        script_path = cand if cand.exists() else None
    script_data = json.loads(script_path.read_text(encoding="utf-8")) if script_path else None

    lexicon = load_lexicon(ROOT / "config" / "lexicon.yaml")
    blueprint = load_blueprint(ROOT / "config" / "episode_blueprint.yaml")
    checklist = load_review_checklist(ROOT / "config" / "review_checklist.yaml")

    bp_sections = blueprint.get("sections", []) or []
    bp_section_map = {s["id"]: s for s in bp_sections}
    bp_globals = blueprint.get("global_invariants", {}) or {}
    sec_focus_map = checklist.get("section_review_focus", {}) or {}

    mp3_path = _resolve_build_file(build_dir, manifest["mp3_path"])
    full_audio = AudioSegment.from_mp3(str(mp3_path))

    # Index segments by section
    segs_by_sec: dict[str, list[dict[str, Any]]] = {}
    for seg in manifest.get("segments", []):
        segs_by_sec.setdefault(seg.get("section", "unknown"), []).append(seg)

    script_segs_by_id: dict[str, dict[str, Any]] = {}
    if script_data:
        for s in script_data.get("segments", []):
            script_segs_by_id[s["id"]] = s

    slice_by_sec = {s["section"]: s for s in manifest.get("section_slices", [])}

    # Global acoustic & lint checks
    global_failures: list[str] = []
    global_warnings: list[str] = []

    if script_data:
        lint_rep = lint_script(script_data, lexicon, blueprint)
        for iss in lint_rep.issues:
            line = f"[{iss.code}] ({iss.segment_id}): {iss.message}"
            if iss.severity == "ERROR":
                global_failures.append(line)
            else:
                global_warnings.append(line)

    # Verify pre-audited 30-letter German pronunciation bank when enabled
    spelling_cfg = (lexicon.get("german_spelling") or {})
    if bool(spelling_cfg.get("use_alphabet_bank", True)):
        bank_audit = verify_alphabet_bank(resolve_alphabet_bank_dir(lexicon))
        if not bank_audit["ok"]:
            global_failures.append(
                f"德文 30 字母發音庫未通過檢驗：present={bank_audit['present_count']}/30, "
                f"missing={bank_audit['missing_files']}, unaudited={bank_audit['unaudited_chars']}"
            )

    # Speaker loudness balance check
    zh_rms: list[float] = []
    de_rms: list[float] = []
    for seg in manifest.get("segments", []):
        chunk = full_audio[int(seg["start_ms"]) : int(seg["end_ms"])]
        if chunk.dBFS != float("-inf"):
            if seg["lang"] == "zh-TW":
                zh_rms.append(chunk.dBFS)
            else:
                de_rms.append(chunk.dBFS)
    zh_mean = statistics.mean(zh_rms) if zh_rms else 0.0
    de_mean = statistics.mean(de_rms) if de_rms else 0.0
    speaker_delta_db = round(abs(zh_mean - de_mean), 2)
    if speaker_delta_db > 1.5:
        global_failures.append(f"雙主持人響度落差過大：{speaker_delta_db} dB（上限 1.5 dB）")

    # Loudnorm check
    lm = manifest.get("loudnorm_metrics", {}) or {}
    try:
        out_i = float(lm.get("output_i", -16.0))
        out_tp = float(lm.get("output_tp", -1.5))
        if abs(out_i - (-16.0)) > 1.2:
            global_warnings.append(f"整體響度 {out_i:.2f} LUFS 偏離目標 -16.0 LUFS")
        if out_tp > -0.8:
            global_failures.append(f"True Peak 過高 ({out_tp:.2f} dBTP > -0.8 dBTP)，有削波風險")
    except (TypeError, ValueError):
        pass

    # Evaluate EVERY canonical section independently!
    section_reports: list[dict[str, Any]] = []
    total_zh_fixes = 0
    total_drills = 0

    canonical_ids = [s["id"] for s in bp_sections] or list(segs_by_sec.keys())
    for sec_id in canonical_ids:
        sec_rule = bp_section_map.get(sec_id, {})
        segs = segs_by_sec.get(sec_id, [])
        slice_info = slice_by_sec.get(sec_id, {})
        sec_failures: list[str] = []
        sec_warnings: list[str] = []
        zh_fixes_in_sec: list[dict[str, Any]] = []
        drills_in_sec: list[dict[str, Any]] = []
        seg_clip_paths: list[str] = []

        if not segs:
            sec_failures.append(f"缺少規範段落 '{sec_id}'（未在腳本中出現）")

        # 1. Verify section slice MP3 exists and is clean
        slice_rel = slice_info.get("slice_path") or f"sections/{sec_rule.get('slice_filename', f'{sec_id}.mp3')}"
        slice_abs = build_dir / slice_rel
        slice_dbfs = 0.0
        slice_peak = 0.0
        slice_dur_s = 0.0
        if not slice_abs.exists() or slice_abs.stat().st_size < 1024:
            sec_failures.append(f"段落片狀音檔缺失或過小：{slice_rel}")
        else:
            sec_aud = AudioSegment.from_mp3(str(slice_abs))
            slice_dbfs = round(sec_aud.dBFS, 2)
            slice_peak = round(sec_aud.max_dBFS, 2)
            slice_dur_s = round(len(sec_aud) / 1000.0, 2)
            if slice_peak > -0.3:
                sec_failures.append(f"段落片狀音檔接近削波（peak={slice_peak} dBFS）：{slice_rel}")

        # 2. Verify every individual segment inside this section
        min_de_pause = int(sec_rule.get("min_pause_after_ms", bp_globals.get("de_min_pause_after_ms", 1100)))
        rate_bounds = sec_rule.get("de_rate_range")

        for seg_idx, seg in enumerate(segs):
            sid = seg["id"]
            clip_rel = seg.get("segment_clip", "")
            if clip_rel:
                seg_clip_paths.append(clip_rel)
                clip_abs = build_dir / clip_rel
                if not clip_abs.exists() or clip_abs.stat().st_size < 512:
                    sec_failures.append(f"單句片狀音檔缺失或異常 ({sid}): {clip_rel}")
            else:
                sec_failures.append(f"段落 {sid} 未輸出獨立片狀音檔（build/segments/）")

            # Segment timing & clipping check
            s_ms, e_ms = int(seg["start_ms"]), int(seg["end_ms"])
            chunk = full_audio[s_ms:e_ms]
            dur_s = len(chunk) / 1000.0
            if dur_s < 0.35:
                sec_failures.append(f"{sid}: 音檔異常過短 ({dur_s:.2f}s)")
            if chunk.max_dBFS > -0.3:
                sec_failures.append(f"{sid}: 音訊接近削波 ({chunk.max_dBFS:.2f} dBFS)")

            # Pause check (skip very last segment of episode)
            is_very_last = seg["id"] == manifest["segments"][-1]["id"]
            actual_pause = int(seg.get("pause_after_actual_ms", 0))
            if not is_very_last and seg["lang"] == "de-DE" and actual_pause < 1100:
                sec_failures.append(f"{sid}: 德文句後思考留白不足 ({actual_pause}ms < 1100ms)")

            if seg["lang"] == "zh-TW":
                # Verify Chinese pronunciation annotation & zero unreviewed alerts
                raw_seg = script_segs_by_id.get(sid, seg)
                zh_res = resolve_zh_pronunciation(raw_seg, lexicon)
                for fx in zh_res.applied_fixes:
                    total_zh_fixes += 1
                    zh_fixes_in_sec.append({
                        "segment_id": sid,
                        "from": fx.src,
                        "to": fx.dst,
                        "from_zhuyin": fx.src_zhuyin,
                        "to_zhuyin": fx.dst_zhuyin,
                        "source": fx.source,
                    })
                for al in zh_res.alerts:
                    sec_warnings.append(f"{sid} [中文讀音待確認]: {al}")
            else:
                # German pronunciation, translation, rate & slow spelling verification
                if not str(seg.get("translation_zh", "")).strip():
                    sec_warnings.append(f"{sid}: 缺少台灣中文翻譯（translation_zh）")
                if rate_bounds:
                    r_val = float(seg.get("rate", 0.78))
                    if r_val < rate_bounds[0] or r_val > rate_bounds[1]:
                        sec_warnings.append(f"{sid}: 德文語速 {r_val} 超出段落建議範圍 {rate_bounds}")

                vdrill = seg.get("vocab_drill")
                if vdrill:
                    total_drills += 1
                    gap_audit = vdrill.get("acoustic_gap_audit", {}) or {}
                    min_gap = int(gap_audit.get("min_gap_ms", 0))
                    meets_300 = bool(gap_audit.get("meets_300ms_floor", False))
                    spell_word = str(vdrill.get("spell", ""))
                    special_exp = vdrill.get("special_chars_expanded", []) or []

                    # Verify every ä/ö/ü/ß in spell word was explicitly expanded to Umlaut / scharfes S
                    expected_specials = [ch for ch in spell_word.lower() if ch in ("ä", "ö", "ü", "ß")]
                    expanded_chars = [item.get("char") for item in special_exp if item.get("char") in ("ä", "ö", "ü", "ß")]
                    umlaut_ok = len(expected_specials) == len(expanded_chars)
                    for item in special_exp:
                        ch = item.get("char")
                        sp = item.get("spoken", "")
                        if ch in ("ä", "ö", "ü") and "Umlaut" not in sp:
                            umlaut_ok = False
                        if ch == "ß" and "scharf" not in sp.lower():
                            umlaut_ok = False

                    if not meets_300:
                        sec_failures.append(
                            f"{sid} ({vdrill.get('phrase')}): 單字拼讀實測最小字母間隔 {min_gap}ms < 300ms！"
                        )
                    if not umlaut_ok:
                        sec_failures.append(
                            f"{sid} ({vdrill.get('phrase')}): 含 Umlaut/ß 卻未正確展開為 A/O/U Umlaut 或 scharfes S！"
                        )
                    drills_in_sec.append({
                        "segment_id": sid,
                        "phrase": vdrill.get("phrase", ""),
                        "spell": spell_word,
                        "display_spelling": vdrill.get("display_spelling", ""),
                        "min_gap_ms": min_gap,
                        "avg_gap_ms": gap_audit.get("avg_gap_ms", 0.0),
                        "meets_300ms_floor": meets_300,
                        "umlaut_scharf_ok": umlaut_ok,
                        "special_chars_expanded": special_exp,
                    })
                elif sec_id == "breakdown" and seg.get("anki_clip_name"):
                    sec_failures.append(
                        f"{sid} ({seg['anki_clip_name']}): 核心單字示範缺少 vocab_drill 慢速逐字母拼讀！"
                    )

        # 3. Section-level pedagogical checks
        if sec_id == "story_normal":
            slow_segs = segs_by_sec.get("story_slow", [])
            if slow_segs and len(segs) != len(slow_segs):
                sec_warnings.append(
                    f"story_normal ({len(segs)} 句) 與 story_slow ({len(slow_segs)} 句) 未 1:1 逐句對齊"
                )
        if sec_id == "challenge":
            min_ch = int(sec_rule.get("min_challenge_pause_ms", 4500))
            if not any(s.get("shadowing_hint") and int(s.get("pause_after_actual_ms", 0)) >= min_ch for s in segs):
                sec_failures.append(f"challenge 段落缺少 >= {min_ch}ms 的互動思考提問留白")

        status = "FAIL" if sec_failures else ("WARN" if sec_warnings else "PASS")
        focus = sec_focus_map.get(sec_id, {})
        section_reports.append({
            "order": int(sec_rule.get("order", len(section_reports) + 1)),
            "section": sec_id,
            "title": slice_info.get("title") or focus.get("title") or sec_id,
            "status": status,
            "slice_path": slice_rel,
            "duration_s": slice_dur_s,
            "dbfs": slice_dbfs,
            "peak_dbfs": slice_peak,
            "segment_count": len(segs),
            "segment_clips": seg_clip_paths,
            "zh_pronunciation_fixes": zh_fixes_in_sec,
            "vocab_drills": drills_in_sec,
            "failures": sec_failures,
            "warnings": sec_warnings,
            "pronunciation_focus": focus.get("pronunciation_focus", []),
            "pedagogy_focus": focus.get("pedagogy_focus", []),
        })

    any_fail = bool(global_failures) or any(sr["status"] == "FAIL" for sr in section_reports)
    overall_status = "FAIL" if any_fail else ("WARN" if (global_warnings or any(sr["status"] == "WARN" for sr in section_reports)) else "PASS")

    report = {
        "episode_id": ep_id,
        "title": manifest.get("title", ""),
        "blueprint_version": blueprint.get("version", "2.0"),
        "overall_status": overall_status,
        "summary": {
            "duration_s": round(len(full_audio) / 1000.0, 2),
            "sections_total": len(section_reports),
            "sections_passed": sum(1 for sr in section_reports if sr["status"] != "FAIL"),
            "sections_failed": sum(1 for sr in section_reports if sr["status"] == "FAIL"),
            "zh_tw_mean_dbfs": round(zh_mean, 2),
            "de_de_mean_dbfs": round(de_mean, 2),
            "speaker_delta_db": speaker_delta_db,
            "zh_pronunciation_fixes_count": total_zh_fixes,
            "vocab_spelling_drills_count": total_drills,
        },
        "global_failures": global_failures,
        "global_warnings": global_warnings,
        "sections": section_reports,
    }

    # Save JSON + Markdown review reports inside build/
    json_out = build_dir / f"{ep_id}_review_report.json"
    md_out = build_dir / f"{ep_id}_review_report.md"
    json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_out.write_text(_render_review_markdown(report), encoding="utf-8")

    _print_console_summary(report, md_out)
    if strict and overall_status == "FAIL":
        raise SystemExit(f"Review Loop Gate FAILED for {ep_id}! Fix failing section(s) and re-run pipeline.")
    return report


def _render_review_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# 逐段複查報告（Per-Section Review Loop）— {report['episode_id']}",
        "",
        f"- **集數標題**：{report['title']}",
        f"- **藍圖版本**：`v{report['blueprint_version']}`",
        f"- **自動複查總結果**：**`{report['overall_status']}`**（通過 `{s['sections_passed']}/{s['sections_total']}` 段）",
        f"- **總長度**：`{s['duration_s']}s`｜雙語響度差：`{s['speaker_delta_db']} dB`（小安 `{s['zh_tw_mean_dbfs']} dBFS` vs Lukas `{s['de_de_mean_dbfs']} dBFS`）",
        f"- **中文口語／破音字校正處數**：`{s['zh_pronunciation_fixes_count']}`｜**德文慢速拼讀單字組數**：`{s['vocab_spelling_drills_count']}`",
        "",
        "## 一、五大標準段落複查總覽",
        "",
        "| 順序 | 段落 | 片狀音檔（Repo 路徑） | 句數 | 時長 | 響度 / 峰值 | 狀態 |",
        "|---:|---|---|---:|---:|---|---|",
    ]
    for sr in report["sections"]:
        icon = {"PASS": "✅ PASS", "WARN": "⚠️ WARN", "FAIL": "❌ FAIL"}.get(sr["status"], sr["status"])
        lines.append(
            f"| {sr['order']} | **{sr['title']}** (`{sr['section']}`) | `{sr['slice_path']}` | "
            f"{sr['segment_count']} | {sr['duration_s']}s | {sr['dbfs']} / {sr['peak_dbfs']} dBFS | {icon} |"
        )

    if report["global_failures"]:
        lines.extend(["", "## ❌ 全域阻斷項目（必須修復後重跑）"])
        for f in report["global_failures"]:
            lines.append(f"- {f}")
    if report["global_warnings"]:
        lines.extend(["", "## ⚠️ 全域提醒項目"])
        for w in report["global_warnings"]:
            lines.append(f"- {w}")

    lines.extend(["", "## 二、逐段詳細複查清單（發音 × 教學細節 × 片狀音檔）"])
    for sr in report["sections"]:
        icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}.get(sr["status"], "")
        heading = sr["title"] if str(sr["title"]).startswith(f"{sr['order']}.") else f"{sr['order']}. {sr['title']}"
        lines.extend([
            "",
            f"### {icon} {heading} (`{sr['section']}`)",
            f"- **段落片狀音檔**：`{sr['slice_path']}`（共 `{sr['segment_count']}` 支單句片狀音檔置於 `segments/`）",
        ])
        if sr["failures"]:
            lines.append("- **❌ 自動阻斷異常**：")
            for x in sr["failures"]:
                lines.append(f"  - {x}")
        if sr["warnings"]:
            lines.append("- **⚠️ 自動提醒**：")
            for x in sr["warnings"]:
                lines.append(f"  - {x}")
        if sr["zh_pronunciation_fixes"]:
            lines.append("- **🇹🇼 本段中文口語／破音字校正**：")
            for fx in sr["zh_pronunciation_fixes"]:
                lines.append(
                    f"  - `{fx['segment_id']}`：`{fx['from']}` ({fx['from_zhuyin']}) → `{fx['to']}` ({fx['to_zhuyin']}) `[{fx['source']}]`"
                )
        if sr["vocab_drills"]:
            lines.append("- **🇩🇪 本段單字慢速拼讀實測驗證**：")
            lines.append("  | 段落 | 單字片語 | 拼讀序列 | 實測最小字母間隔 | 平均間隔 | >=0.3s | Umlaut/ß 明講 |")
            lines.append("  |---|---|---|---:|---:|:---:|:---:|")
            for dr in sr["vocab_drills"]:
                g_ok = "✅" if dr["meets_300ms_floor"] else "❌"
                u_ok = "✅" if dr["umlaut_scharf_ok"] else "❌"
                lines.append(
                    f"  | `{dr['segment_id']}` | {dr['phrase']} | `{dr['display_spelling']}` | "
                    f"{dr['min_gap_ms']}ms | {dr['avg_gap_ms']}ms | {g_ok} | {u_ok} |"
                )
        if sr["pronunciation_focus"]:
            lines.append("- **🎙️ 實聽複查重點（發音）**：")
            for item in sr["pronunciation_focus"]:
                lines.append(f"  - [ ] {item}")
        if sr["pedagogy_focus"]:
            lines.append("- **🎓 實聽複查重點（A2→B1 教學引導）**：")
            for item in sr["pedagogy_focus"]:
                lines.append(f"  - [ ] {item}")

    lines.append("")
    return "\n".join(lines)


def _print_console_summary(report: dict[str, Any], md_out: Path) -> None:
    s = report["summary"]
    print(f"\n=== Per-Section Review Loop ({report['overall_status']}) ===")
    print(
        f"  Sections passed: {s['sections_passed']}/{s['sections_total']} | "
        f"Speaker delta: {s['speaker_delta_db']} dB | "
        f"ZH fixes: {s['zh_pronunciation_fixes_count']} | "
        f"DE spelling drills: {s['vocab_spelling_drills_count']}"
    )
    for sr in report["sections"]:
        drill_note = ""
        if sr["vocab_drills"]:
            min_g = min(d["min_gap_ms"] for d in sr["vocab_drills"])
            drill_note = f" | drills={len(sr['vocab_drills'])}, min_letter_gap={min_g}ms"
        print(
            f"  [{sr['status']:4s}] {sr['order']}. {sr['section']:13s} -> {sr['slice_path']} "
            f"({sr['duration_s']}s, {sr['segment_count']} segs{drill_note})"
        )
        for f in sr["failures"]:
            print(f"         [FAIL] {f}")
        for w in sr["warnings"]:
            print(f"         [WARN] {w}")
    for gf in report["global_failures"]:
        print(f"  [GLOBAL FAIL] {gf}")
    print(f"  Review report saved: {md_out}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Per-Section Podcast Review Loop Auditor")
    parser.add_argument("manifest", type=Path, help="Path to build/<ep>_manifest.json")
    parser.add_argument("--script", type=Path, default=None, help="Optional path to script.json")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any automated review gate fails")
    args = parser.parse_args()
    review_episode(args.manifest.resolve(), script_path=args.script.resolve() if args.script else None, strict=args.strict)
