#!/usr/bin/env python3
"""
Taiwanese Mandarin (zh-TW) Pronunciation Annotation, Colloquial Normalization & Audit Engine.

Why this exists:
- Azure DragonLatestNeural (zh-TW-HsiaoChen) rejects SSML <phoneme> tags (HTTP 400),
  and standard neural TTS occasionally produces stiff textbook tones on Taiwanese colloquial
  reduplications (e.g., 「狗狗」 -> stiff góu-gǒu instead of natural 「狗勾」 gǒu-gōu) or misreads
  polyphones (e.g., 「還杯子」 as hái instead of huán).
- This module keeps the displayed transcript (`text`) 100% accurate Traditional Chinese while:
  1. Applying per-segment (`zh_pronunciation`) and global (`lexicon.yaml`) spoken overrides
     strictly to the TTS layer.
  2. Annotating every Chinese segment with full Zhuyin (注音) readings so every episode script
     has a transparent, verifiable pronunciation ledger (`<ep>_zh_pronunciation_report.md`).
  3. Flagging unreviewed high-risk 3rd-tone reduplications (AA) and ambiguous polyphones (e.g. 還)
     so future automated runs never miss colloquial or polyphone corrections.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from pypinyin import Style, pinyin as _pypinyin
except Exception:  # pragma: no cover - graceful fallback if pypinyin unavailable
    Style = None  # type: ignore[assignment]
    _pypinyin = None


CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
REDUP_RE = re.compile(r"([\u4e00-\u9fff])\1")

# Common 3rd-tone characters where colloquial AA noun/nickname reduplication frequently
# shifts to 3rd + 1st (or neutral) in Taiwanese Mandarin when used as a standalone noun.
HIGH_RISK_3RD_REDUP_FALLBACK = {
    "狗", "寶", "馬", "鳥", "水", "果", "餅", "表", "手", "腳", "碗", "椅", "本", "筆", "米", "粉", "老", "小", "矮",
}


@dataclass
class PronunciationFix:
    source: str  # "segment" | "colloquial" | "polyphone" | "spoken"
    src: str
    dst: str
    src_zhuyin: str = ""
    dst_zhuyin: str = ""


@dataclass
class ZhPronunciationResult:
    segment_id: str
    original_text: str
    spoken_text: str
    reviewed: bool = False
    notes: str = ""
    applied_fixes: list[PronunciationFix] = field(default_factory=list)
    annotated_zhuyin: str = ""
    alerts: list[str] = field(default_factory=list)


def to_zhuyin(text: str) -> str:
    """Returns clean space-separated Taiwanese Zhuyin (注音) for CJK text, preserving non-CJK tokens."""
    if not text:
        return ""
    if _pypinyin is None or Style is None:
        return text
    items = _pypinyin(text, style=Style.BOPOMOFO, heteronym=False, errors="default")
    return " ".join(tok[0] for tok in items if tok and tok[0].strip())


def _is_third_tone(ch: str) -> bool:
    if _pypinyin is not None and Style is not None:
        res = _pypinyin(ch, style=Style.BOPOMOFO, heteronym=True)
        if res and res[0]:
            return any("ˇ" in reading for reading in res[0])
    return ch in HIGH_RISK_3RD_REDUP_FALLBACK


def parse_segment_zh_pronunciation(seg: dict[str, Any]) -> tuple[dict[str, str], bool, str, list[str]]:
    """
    Parses optional `zh_pronunciation` field on a zh-TW segment.
    Supports two ergonomic formats:
      1) Simple map: {"狗狗": "狗勾", "還杯子": "環杯子"}
      2) Rich object: {"reviewed": true, "overrides": {"狗狗": "狗勾"}, "notes": "..."}
    Returns (overrides, reviewed, notes, schema_errors).
    """
    raw = seg.get("zh_pronunciation")
    if raw is None:
        return {}, False, "", []
    if not isinstance(raw, dict):
        return {}, False, "", [f"zh_pronunciation must be an object/dict, got {type(raw).__name__}."]

    errors: list[str] = []
    # Rich object detection
    rich_keys = {"reviewed", "overrides", "notes"}
    if any(k in raw for k in rich_keys):
        reviewed = bool(raw.get("reviewed", False))
        notes = str(raw.get("notes", "")).strip()
        ov_raw = raw.get("overrides", {})
        if ov_raw is None:
            ov_raw = {}
        if not isinstance(ov_raw, dict):
            errors.append("zh_pronunciation.overrides must be a dict mapping original -> spoken text.")
            return {}, reviewed, notes, errors
        overrides: dict[str, str] = {}
        for k, v in ov_raw.items():
            if not isinstance(k, str) or not isinstance(v, str):
                errors.append(f"zh_pronunciation.overrides entry ({k!r}: {v!r}) must be string -> string.")
            else:
                overrides[k] = v
        # If explicit overrides were authored by the writer, mark as reviewed unless explicitly false
        if overrides and "reviewed" not in raw:
            reviewed = True
        return overrides, reviewed, notes, errors

    # Short map format: {"狗狗": "狗勾"}
    overrides = {}
    for k, v in raw.items():
        if not isinstance(k, str) or not isinstance(v, str):
            errors.append(f"zh_pronunciation entry ({k!r}: {v!r}) must be string -> string.")
        else:
            overrides[k] = v
    return overrides, bool(overrides), "", errors


def resolve_zh_pronunciation(seg: dict[str, Any], lexicon: dict[str, Any]) -> ZhPronunciationResult:
    """
    Resolves final TTS spoken Chinese text, applies per-segment and global Taiwanese overrides,
    computes Zhuyin reading annotations, and detects unreviewed polyphone / tone-sandhi risks.
    """
    seg_id = str(seg.get("id", "unknown"))
    original_text = str(seg.get("text", "")).strip()
    base_text = str(seg.get("tts_text", "")).strip() or original_text
    seg_overrides, reviewed, notes, _ = parse_segment_zh_pronunciation(seg)

    out = base_text
    applied: list[PronunciationFix] = []
    fixed_spans: set[str] = set()

    # Priority order:
    # 1. Explicit per-segment zh_pronunciation overrides
    # 2. Global Taiwanese colloquial overrides (e.g. 狗狗 -> 狗勾)
    # 3. Global Mandarin polyphone overrides (e.g. 還杯子 -> 環杯子)
    # 4. Global spoken token overrides (e.g. B1 -> B一, LED -> L-E-D)
    layers: list[tuple[str, dict[str, str]]] = [
        ("segment", seg_overrides),
        ("colloquial", lexicon.get("zh_tw_colloquial_overrides", {}) or {}),
        ("polyphone", lexicon.get("zh_tw_polyphone_overrides", {}) or {}),
        ("spoken", lexicon.get("zh_tw_spoken_overrides", {}) or {}),
    ]

    for source_name, mapping in layers:
        for src in sorted(mapping.keys(), key=len, reverse=True):
            dst = mapping[src]
            if not src or src == dst:
                continue
            if src in out:
                out = out.replace(src, dst)
                fixed_spans.add(src)
                applied.append(
                    PronunciationFix(
                        source=source_name,
                        src=src,
                        dst=dst,
                        src_zhuyin=to_zhuyin(src) if CJK_CHAR_RE.search(src) else src,
                        dst_zhuyin=to_zhuyin(dst) if CJK_CHAR_RE.search(dst) else dst,
                    )
                )

    # Also detect if explicit tts_text manually diverged from original_text
    if seg.get("tts_text") and seg.get("tts_text").strip() != original_text:
        reviewed = True

    # Build annotated Zhuyin reading of the FINAL spoken text
    annotated_zhuyin = to_zhuyin(out)

    # Audit for unreviewed pronunciation traps (only on original_text tokens not already fixed)
    alerts: list[str] = []
    if not reviewed:
        # 1) Check 3rd-tone reduplications (AA) not covered by fixes or safe allowlist
        safe_redups = set(lexicon.get("zh_tw_safe_3rd_reduplications", []) or [])
        for m in REDUP_RE.finditer(original_text):
            pair = m.group(0)
            ch = m.group(1)
            if pair in safe_redups or any(pair in fx or fx in pair for fx in fixed_spans):
                continue
            if _is_third_tone(ch):
                alerts.append(
                    f"三聲疊字「{pair}」({to_zhuyin(pair)}) 在台灣口語中常變調為「三聲＋一聲／輕聲」（例：狗狗→狗勾），"
                    f"請於 zh_pronunciation 明確標註校正讀音或確認 reviewed: true。"
                )

        # 2) Check ambiguous polyphone 「還」 (huán vs hái) not covered by safe hái phrases or fixes
        safe_hai = lexicon.get("zh_tw_safe_hai_phrases", []) or []
        if "還" in out:
            masked = out
            for phrase in sorted(safe_hai, key=len, reverse=True):
                masked = masked.replace(phrase, "□" * len(phrase))
            if "還" in masked:
                alerts.append(
                    "偵測到未標註的破音字「還」（可能讀 ㄏㄞˊ 或 ㄏㄨㄢˊ，如「還杯子→環杯子」），"
                    "請於 zh_pronunciation 明確標註讀音校正或確認 reviewed: true。"
                )

    return ZhPronunciationResult(
        segment_id=seg_id,
        original_text=original_text,
        spoken_text=out,
        reviewed=reviewed or bool(applied),
        notes=notes,
        applied_fixes=applied,
        annotated_zhuyin=annotated_zhuyin,
        alerts=alerts,
    )


def generate_zh_pronunciation_report(
    script_data: dict[str, Any],
    lexicon: dict[str, Any],
    out_path: Path | None = None,
) -> tuple[str, list[ZhPronunciationResult]]:
    """
    Generates a full Markdown Chinese Pronunciation Annotation & Correction Report
    for every zh-TW segment in an episode.
    """
    results: list[ZhPronunciationResult] = []
    for seg in script_data.get("segments", []):
        if seg.get("lang") == "zh-TW":
            results.append(resolve_zh_pronunciation(seg, lexicon))

    total_fixes = sum(len(r.applied_fixes) for r in results)
    total_alerts = sum(len(r.alerts) for r in results)

    lines = [
        f"# 中文原稿讀音標註與校正報告 — {script_data.get('episode_id', '')}",
        "",
        f"- **集數標題**：{script_data.get('title', '')}",
        f"- **中文段落數**：{len(results)}",
        f"- **自動／人工校正讀音處數**：{total_fixes}",
        f"- **待確認破音字／疊字提醒**：{total_alerts}",
        "",
        "## 逐段讀音標註與校正對照表",
        "",
        "| 段落 | 中文原稿（顯示用） | 校正後語音稿（TTS 實際唸法） | 注音標註 | 校正項目與備註 |",
        "|---|---|---|---|---|",
    ]

    for r in results:
        fix_strs = [
            f"`{fx.src}` ({fx.src_zhuyin}) → `{fx.dst}` ({fx.dst_zhuyin}) [{fx.source}]"
            for fx in r.applied_fixes
        ]
        if r.notes:
            fix_strs.append(f"📝 {r.notes}")
        if r.alerts:
            fix_strs.extend(f"⚠️ {a}" for a in r.alerts)
        if not fix_strs:
            fix_strs.append("✅ 標準台灣口語讀音無異常")

        orig_esc = r.original_text.replace("|", "\\|")
        spoken_esc = r.spoken_text.replace("|", "\\|")
        zhuyin_esc = r.annotated_zhuyin.replace("|", "\\|")
        detail_esc = "<br>".join(fix_strs).replace("|", "\\|")
        lines.append(f"| `{r.segment_id}` | {orig_esc} | {spoken_esc} | {zhuyin_esc} | {detail_esc} |")

    md = "\n".join(lines) + "\n"
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
    return md, results


if __name__ == "__main__":
    import yaml

    if len(sys.argv) < 2:
        print("Usage: python zh_pronunciation.py <script.json> [output_report.md]")
        sys.exit(2)
    sp = Path(sys.argv[1]).resolve()
    out_md = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
    lex_path = Path(__file__).parent / "config" / "lexicon.yaml"
    script = json.loads(sp.read_text(encoding="utf-8"))
    lex = yaml.safe_load(lex_path.read_text(encoding="utf-8"))
    md, res = generate_zh_pronunciation_report(script, lex, out_md)
    fixes = [(r.segment_id, fx) for r in res for fx in r.applied_fixes]
    alerts = [(r.segment_id, a) for r in res for a in r.alerts]
    print(f"=== zh-TW Pronunciation Audit ({sp.parent.name}) ===")
    print(f"  Chinese segments: {len(res)} | Corrections applied: {len(fixes)} | Unreviewed alerts: {len(alerts)}")
    for sid, fx in fixes:
        print(f"  [FIX] ({sid}) {fx.src} ({fx.src_zhuyin}) -> {fx.dst} ({fx.dst_zhuyin}) [{fx.source}]")
    for sid, a in alerts:
        print(f"  [ALERT] ({sid}) {a}")
    if out_md:
        print(f"  Report saved to: {out_md}")
