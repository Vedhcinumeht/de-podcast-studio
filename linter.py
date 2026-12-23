"""
Strict Script Schema, Canonical Blueprint, Language-Purity, Taiwan Localization,
Chinese Pronunciation Annotation & German Slow Spelling Linter.

Enforces:
1. Canonical 5-section Episode Blueprint (config/episode_blueprint.yaml) for cross-episode stability
2. Zero mid-sentence code-switching contamination & strict Taiwan Traditional Chinese localization
3. Chinese spoken pronunciation annotation & colloquial/polyphone audit (zh_pronunciation.py)
4. German slow vocabulary spelling drill validation (>= 300ms letter gap, Umlaut/scharfes S rules)
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from de_spelling import parse_vocab_drill
from zh_pronunciation import parse_segment_zh_pronunciation, resolve_zh_pronunciation


CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
LATIN_WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9+\-]*")
RAW_DIGIT_RE = re.compile(r"\b\d+[.,]?\d*\b")
GERMAN_UMLAUT_RE = re.compile(r"[äöüßÄÖÜ]")
ABBREV_RE = re.compile(r"\b(?:z\.\s*B\.|d\.\s*h\.|u\.\s*a\.|bzw\.|ca\.|usw\.|Mio\.|Mrd\.|Std\.|Min\.|Nr\.|Str\.)", re.IGNORECASE)


@dataclass
class LintIssue:
    severity: str  # "ERROR" | "WARN"
    segment_id: str
    code: str
    message: str


@dataclass
class LintReport:
    issues: list[LintIssue] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not any(i.severity == "ERROR" for i in self.issues)

    def print_summary(self) -> None:
        print(f"=== Script Lint Report ({'PASS' if self.ok else 'FAIL'}) ===")
        for k, v in self.stats.items():
            print(f"  {k}: {v}")
        if not self.issues:
            print("  No issues found.")
        else:
            for issue in self.issues:
                print(f"  [{issue.severity}] ({issue.segment_id}) {issue.code}: {issue.message}")


def load_lexicon(lexicon_path: Path) -> dict[str, Any]:
    with open(lexicon_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_blueprint(blueprint_path: Path | None = None) -> dict[str, Any]:
    path = blueprint_path or (Path(__file__).parent / "config" / "episode_blueprint.yaml")
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def normalize_for_tts(
    text: str,
    lang: str,
    lexicon: dict[str, Any],
    seg_overrides: dict[str, str] | None = None,
) -> str:
    """Applies deterministic spoken-form normalization before sending to TTS."""
    out = text
    if lang == "de-DE":
        repls = lexicon.get("german_replacements", {}) or {}
        for src in sorted(repls.keys(), key=len, reverse=True):
            out = out.replace(src, repls[src])
    elif lang == "zh-TW":
        layers: list[dict[str, str]] = []
        if seg_overrides:
            layers.append(seg_overrides)
        for key_name in ("zh_tw_colloquial_overrides", "zh_tw_polyphone_overrides", "zh_tw_spoken_overrides"):
            layers.append(lexicon.get(key_name, {}) or {})
        for overrides in layers:
            for src in sorted(overrides.keys(), key=len, reverse=True):
                dst = overrides[src]
                if src and src != dst:
                    out = out.replace(src, dst)
    return out


def _count_german_sentences(text: str) -> int:
    cleaned = ABBREV_RE.sub("ABBREV", text.strip())
    # Count terminal sentence boundaries
    parts = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", cleaned) if p.strip()]
    return max(1, len(parts))


def lint_script(
    script_data: dict[str, Any],
    lexicon: dict[str, Any],
    blueprint: dict[str, Any] | None = None,
) -> LintReport:
    report = LintReport()
    bp = blueprint if blueprint is not None else load_blueprint()
    segments = script_data.get("segments", [])
    allowed_latin = set(lexicon.get("zh_tw_allowed_latin", []))
    tw_forbidden = lexicon.get("taiwan_forbidden_terms", {})
    de_repls = lexicon.get("german_replacements", {})
    de_verified_acronyms = set(lexicon.get("de_verified_acronyms", []))

    bp_globals = bp.get("global_invariants", {}) or {}
    bp_sections = bp.get("sections", []) or []
    bp_section_map = {s["id"]: s for s in bp_sections}
    bp_section_order = [s["id"] for s in bp_sections]

    zh_count = 0
    de_count = 0
    shadowing_count = 0
    de_words_story = 0
    vocab_drill_count = 0
    zh_pron_fixes_count = 0
    zh_pron_alerts_count = 0
    sections_seen_ordered: list[str] = []
    segments_by_section: dict[str, list[dict[str, Any]]] = {}

    # Episode-level metadata checks from Blueprint
    vocab_list = script_data.get("vocabulary", []) or []
    min_vocab = int(bp_globals.get("min_vocabulary_count", 0))
    if min_vocab and len(vocab_list) < min_vocab:
        report.issues.append(
            LintIssue("WARN", "episode", "FEW_VOCABULARY", f"vocabulary has {len(vocab_list)} items (< {min_vocab}).")
        )
    if not (script_data.get("source_urls") or []):
        report.issues.append(
            LintIssue("WARN", "episode", "MISSING_SOURCE_URLS", "Episode should list verified news source_urls.")
        )

    for idx, seg in enumerate(segments):
        seg_id = seg.get("id", f"idx_{idx}")
        lang = seg.get("lang")
        speaker = seg.get("speaker")
        text = seg.get("text", "").strip()
        section = seg.get("section", "unknown")

        if not sections_seen_ordered or sections_seen_ordered[-1] != section:
            sections_seen_ordered.append(section)
        segments_by_section.setdefault(section, []).append(seg)

        if not text:
            report.issues.append(LintIssue("ERROR", seg_id, "EMPTY_TEXT", "Segment text is empty."))
            continue

        if lang not in ("zh-TW", "de-DE"):
            report.issues.append(
                LintIssue("ERROR", seg_id, "INVALID_LANG", f"Unsupported lang={lang!r}. Must be zh-TW or de-DE.")
            )
            continue

        # Enforce strict speaker-to-language binding (prevents voice/accent contamination!)
        if lang == "zh-TW" and speaker != "host_tw":
            report.issues.append(
                LintIssue("ERROR", seg_id, "SPEAKER_LANG_MISMATCH", f"zh-TW segment assigned to speaker={speaker!r}.")
            )
        if lang == "de-DE" and speaker != "host_de":
            report.issues.append(
                LintIssue("ERROR", seg_id, "SPEAKER_LANG_MISMATCH", f"de-DE segment assigned to speaker={speaker!r}.")
            )

        # Blueprint section-specific speaker check
        sec_rule = bp_section_map.get(section)
        if sec_rule:
            allowed_spks = sec_rule.get("allowed_speakers", [])
            if allowed_spks and speaker not in allowed_spks:
                report.issues.append(
                    LintIssue(
                        "ERROR",
                        seg_id,
                        "SECTION_SPEAKER_VIOLATION",
                        f"Section '{section}' only allows speakers {allowed_spks}, got {speaker!r}.",
                    )
                )

        if lang == "zh-TW":
            zh_count += 1
            # Validate zh_pronunciation schema
            _, _, _, pron_schema_errs = parse_segment_zh_pronunciation(seg)
            for err in pron_schema_errs:
                report.issues.append(LintIssue("ERROR", seg_id, "INVALID_ZH_PRONUNCIATION", err))

            # Resolve Chinese pronunciation annotations, overrides, and risk alerts
            zh_res = resolve_zh_pronunciation(seg, lexicon)
            zh_pron_fixes_count += len(zh_res.applied_fixes)
            for alert in zh_res.alerts:
                zh_pron_alerts_count += 1
                report.issues.append(LintIssue("WARN", seg_id, "ZH_PRONUNCIATION_REVIEW", alert))

            max_zh_chars = int(bp_globals.get("zh_max_chars_per_turn", 105))
            if len(text) > max_zh_chars:
                report.issues.append(
                    LintIssue(
                        "WARN",
                        seg_id,
                        "LONG_MONOLOGUE",
                        f"zh-TW turn is {len(text)} chars (>{max_zh_chars}). Break into lively back-and-forth with Lukas!",
                    )
                )
            # Forbid meta-talk in intro
            if sec_rule and sec_rule.get("forbid_meta_talk"):
                for meta_phrase in bp_globals.get("forbidden_meta_phrases", []) or []:
                    if meta_phrase in text:
                        report.issues.append(
                            LintIssue(
                                "WARN",
                                seg_id,
                                "INTRO_META_TALK",
                                f"Avoid podcast meta-commentary ({meta_phrase!r}) in intro; dive straight into today's topic!",
                            )
                        )
            # Check for German umlauts or disallowed Latin words inside zh-TW
            if GERMAN_UMLAUT_RE.search(text):
                report.issues.append(
                    LintIssue("ERROR", seg_id, "GERMAN_IN_ZH", f"German umlaut found in zh-TW segment: {text!r}")
                )
            for m in LATIN_WORD_RE.finditer(text):
                tok = m.group(0)
                if tok not in allowed_latin:
                    report.issues.append(
                        LintIssue(
                            "ERROR",
                            seg_id,
                            "CODE_SWITCH_IN_ZH",
                            f"Disallowed Latin/German token {tok!r} in zh-TW segment. Split into host_de segment!",
                        )
                    )
            # Warn on TTS-hostile Chinese particles (ignore natural '哈囉' and exclamation '喔！')
            clean_for_p = text.replace("哈囉", "").replace("喔！", "")
            for bad_p in ("欸", "耶", "喔", "囉"):
                if bad_p in clean_for_p:
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            seg_id,
                            "TTS_HOSTILE_PARTICLE",
                            f"Particle {bad_p!r} often sounds stiff/robotic in neural TTS; prefer natural phrasing (啊/吧/嗎/呢).",
                        )
                    )
            # Check Taiwan localization guardrails
            for bad, good in tw_forbidden.items():
                if bad in text:
                    report.issues.append(
                        LintIssue(
                            "ERROR",
                            seg_id,
                            "NON_TAIWAN_TERM",
                            f"Found non-Taiwan term {bad!r}; use {good!r} instead.",
                        )
                    )
        else:
            de_count += 1
            tts_text = seg.get("tts_text", "").strip() or normalize_for_tts(text, "de-DE", lexicon)

            # Translation completeness for A2->B1 learners
            if bp_globals.get("require_translation_on_de") and not str(seg.get("translation_zh", "")).strip():
                report.issues.append(
                    LintIssue("WARN", seg_id, "MISSING_TRANSLATION_ZH", "de-DE segment missing Taiwanese translation_zh.")
                )

            # Blueprint section-specific rate & sentence length guardrails
            if sec_rule:
                rate_bounds = sec_rule.get("de_rate_range")
                if rate_bounds and "rate" in seg:
                    r_val = float(seg["rate"])
                    if r_val < rate_bounds[0] or r_val > rate_bounds[1]:
                        report.issues.append(
                            LintIssue(
                                "WARN",
                                seg_id,
                                "SECTION_RATE_OUT_OF_RANGE",
                                f"Section '{section}' expects de-DE rate in {rate_bounds}, got {r_val}.",
                            )
                        )
                max_words = sec_rule.get("de_max_words_per_segment")
                word_cnt = len(text.split())
                if max_words and not seg.get("vocab_drill") and word_cnt > int(max_words):
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            seg_id,
                            "LONG_DE_SEGMENT",
                            f"de-DE segment has {word_cnt} words (> {max_words}) in '{section}'; split for A2 comprehension.",
                        )
                    )
                if sec_rule.get("single_sentence_per_de_segment"):
                    sent_cnt = _count_german_sentences(text)
                    if sent_cnt > 1:
                        report.issues.append(
                            LintIssue(
                                "WARN",
                                seg_id,
                                "MULTI_SENTENCE_IN_STORY",
                                f"Section '{section}' requires 1 German sentence per segment for thinking pauses (detected {sent_cnt}).",
                            )
                        )

            # Validate optional vocab_drill slow spelling specification
            drill_spec, drill_errs = parse_vocab_drill(seg, lexicon)
            for derr in drill_errs:
                report.issues.append(LintIssue("ERROR", seg_id, "INVALID_VOCAB_DRILL", derr))
            if drill_spec is not None:
                vocab_drill_count += 1
            elif section == "breakdown" and seg.get("anki_clip_name"):
                if sec_rule and sec_rule.get("require_drill_for_all_anki_clips"):
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            seg_id,
                            "MISSING_VOCAB_DRILL",
                            f"Core vocab segment ({seg['anki_clip_name']}) in breakdown lacks vocab_drill slow letter-by-letter spelling!",
                        )
                    )

            if seg.get("shadowing_hint"):
                shadowing_count += 1
                pause_ms = int(seg.get("pause_after_ms", 0))
                min_needed = max(1600, min(5000, len(text.split()) * 420))
                if pause_ms < min_needed:
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            seg_id,
                            "SHORT_SHADOWING_PAUSE",
                            f"Shadowing pause {pause_ms}ms may be tight for {len(text.split())} words (recommend >= {min_needed}ms).",
                        )
                    )
            if section == "story_slow":
                de_words_story += len(text.split())

            # Check for CJK leakage in German segment
            if CJK_RE.search(text):
                report.issues.append(
                    LintIssue("ERROR", seg_id, "CJK_IN_DE", f"Chinese character leaked into de-DE segment: {text!r}")
                )
            # Check for unexpanded raw digits or currency/percent in spoken German TTS text
            if RAW_DIGIT_RE.search(tts_text):
                report.issues.append(
                    LintIssue(
                        "WARN",
                        seg_id,
                        "RAW_DIGIT_IN_DE_TTS",
                        f"Raw digits in de-DE tts_text ({tts_text!r}); prefer explicit German words with proper case!",
                    )
                )
            if any(sym in tts_text for sym in ("€", "%", "&", "/")):
                report.issues.append(
                    LintIssue(
                        "WARN",
                        seg_id,
                        "RAW_SYMBOL_IN_DE_TTS",
                        f"Symbol found in de-DE tts_text ({tts_text!r}); expand to spoken German.",
                    )
                )
            # Warn on suspicious ALL-CAPS acronyms that aren't verified or mapped
            for m in re.finditer(r"\b[A-ZÄÖÜ]{2,}\b", tts_text):
                acr = m.group(0)
                if acr not in de_repls and acr not in de_verified_acronyms:
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            seg_id,
                            "UNHANDLED_ACRONYM",
                            f"Acronym {acr!r} in de-DE tts_text may be read as English. Add German phonetic mapping.",
                        )
                    )

    # Canonical Blueprint cross-section structural validation
    if bp_section_order:
        missing = [s for s in bp_section_order if s not in segments_by_section]
        if missing:
            report.issues.append(
                LintIssue(
                    "ERROR" if bp_globals.get("require_all_sections") else "WARN",
                    "episode",
                    "MISSING_SECTIONS",
                    f"Missing canonical blueprint sections: {missing}",
                )
            )
        unknown_secs = [s for s in sections_seen_ordered if s not in bp_section_map]
        if unknown_secs:
            report.issues.append(
                LintIssue(
                    "WARN",
                    "episode",
                    "UNKNOWN_SECTION",
                    f"Non-canonical section names found: {unknown_secs} (canonical: {bp_section_order})",
                )
            )
        known_in_script = [s for s in sections_seen_ordered if s in bp_section_map]
        expected_known = [s for s in bp_section_order if s in segments_by_section]
        if bp_globals.get("strict_section_order") and known_in_script != expected_known:
            report.issues.append(
                LintIssue(
                    "ERROR",
                    "episode",
                    "SECTION_ORDER_VIOLATION",
                    f"Sections out of canonical blueprint order: got {known_in_script}, expected {expected_known}",
                )
            )

        for sec_rule in bp_sections:
            sid = sec_rule["id"]
            segs = segments_by_section.get(sid, [])
            if not segs:
                continue
            min_s = sec_rule.get("min_segments")
            max_s = sec_rule.get("max_segments")
            if min_s and len(segs) < int(min_s):
                report.issues.append(
                    LintIssue("WARN", sid, "SECTION_TOO_SHORT", f"Section '{sid}' has {len(segs)} segments (< {min_s}).")
                )
            if max_s and len(segs) > int(max_s):
                report.issues.append(
                    LintIssue("WARN", sid, "SECTION_TOO_LONG", f"Section '{sid}' has {len(segs)} segments (> {max_s}).")
                )
            req_spks = set(sec_rule.get("required_speakers", []) or [])
            actual_spks = {s.get("speaker") for s in segs}
            if req_spks and not req_spks.issubset(actual_spks):
                report.issues.append(
                    LintIssue(
                        "ERROR",
                        sid,
                        "MISSING_REQUIRED_SPEAKER",
                        f"Section '{sid}' missing required speaker(s): {sorted(req_spks - actual_spks)}",
                    )
                )
            if sec_rule.get("must_align_with_section"):
                ref_sec = sec_rule["must_align_with_section"]
                ref_segs = segments_by_section.get(ref_sec, [])
                if ref_segs and len(segs) != len(ref_segs):
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            sid,
                            "STORY_ALIGNMENT_MISMATCH",
                            f"Section '{sid}' has {len(segs)} sentences vs '{ref_sec}' has {len(ref_segs)} (should align 1:1).",
                        )
                    )
            if sec_rule.get("require_vocab_drills"):
                drills_in_sec = sum(1 for s in segs if s.get("vocab_drill"))
                min_drills = int(sec_rule.get("min_vocab_drills", 1))
                if drills_in_sec < min_drills:
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            sid,
                            "FEW_VOCAB_DRILLS",
                            f"Section '{sid}' has {drills_in_sec} vocab_drill spelling segments (< recommended {min_drills}).",
                        )
                    )
            if sec_rule.get("require_shadowing_prompt"):
                min_ch_pause = int(sec_rule.get("min_challenge_pause_ms", 4500))
                has_prompt = any(
                    s.get("shadowing_hint") and int(s.get("pause_after_ms", 0)) >= min_ch_pause
                    for s in segs
                )
                if not has_prompt:
                    report.issues.append(
                        LintIssue(
                            "WARN",
                            sid,
                            "MISSING_CHALLENGE_PROMPT",
                            f"Section '{sid}' should include a shadowing_hint question with pause_after_ms >= {min_ch_pause}ms.",
                        )
                    )

    report.stats = {
        "total_segments": len(segments),
        "zh_tw_segments": zh_count,
        "de_de_segments": de_count,
        "story_slow_german_words": de_words_story,
        "vocab_spelling_drills": vocab_drill_count,
        "zh_pronunciation_fixes": zh_pron_fixes_count,
        "zh_pronunciation_alerts": zh_pron_alerts_count,
        "shadowing_pauses": shadowing_count,
        "sections_ordered": sections_seen_ordered,
    }
    return report


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python linter.py <script.json> [lexicon.yaml]")
        sys.exit(2)
    script_path = Path(sys.argv[1])
    lex_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).parent / "config" / "lexicon.yaml"
    data = json.loads(script_path.read_text(encoding="utf-8"))
    lex = load_lexicon(lex_path)
    rep = lint_script(data, lex)
    rep.print_summary()
    sys.exit(0 if rep.ok else 1)
