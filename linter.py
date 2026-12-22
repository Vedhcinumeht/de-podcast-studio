"""
Strict Script Schema, Language-Purity, Taiwan Localization & German Pronunciation Linter.
Ensures ZERO mid-sentence code-switching contamination and ZERO unnormalized German symbols/numbers.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
LATIN_WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9+\-]*")
RAW_DIGIT_RE = re.compile(r"\b\d+[.,]?\d*\b")
GERMAN_UMLAUT_RE = re.compile(r"[äöüßÄÖÜ]")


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


def normalize_for_tts(text: str, lang: str, lexicon: dict[str, Any]) -> str:
    """Applies deterministic spoken-form normalization before sending to TTS."""
    out = text
    if lang == "de-DE":
        # Sort longest keys first to avoid partial replacement
        repls = lexicon.get("german_replacements", {})
        for src in sorted(repls.keys(), key=len, reverse=True):
            out = out.replace(src, repls[src])
    elif lang == "zh-TW":
        for key_name in ("zh_tw_polyphone_overrides", "zh_tw_spoken_overrides"):
            overrides = lexicon.get(key_name, {})
            for src in sorted(overrides.keys(), key=len, reverse=True):
                dst = overrides[src]
                if src != dst:
                    out = out.replace(src, dst)
    return out


def lint_script(script_data: dict[str, Any], lexicon: dict[str, Any]) -> LintReport:
    report = LintReport()
    segments = script_data.get("segments", [])
    allowed_latin = set(lexicon.get("zh_tw_allowed_latin", []))
    tw_forbidden = lexicon.get("taiwan_forbidden_terms", {})
    de_repls = lexicon.get("german_replacements", {})
    de_verified_acronyms = set(lexicon.get("de_verified_acronyms", []))

    zh_count = 0
    de_count = 0
    shadowing_count = 0
    de_words_story = 0
    sections_seen: set[str] = set()

    for idx, seg in enumerate(segments):
        seg_id = seg.get("id", f"idx_{idx}")
        lang = seg.get("lang")
        speaker = seg.get("speaker")
        text = seg.get("text", "").strip()
        tts_text = seg.get("tts_text", "").strip() or normalize_for_tts(text, lang or "", lexicon)
        section = seg.get("section", "unknown")
        sections_seen.add(section)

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

        if lang == "zh-TW":
            zh_count += 1
            # Easy-German Conversational Rhythm Guardrail: keep turns snappy like real banter
            if len(text) > 105:
                report.issues.append(
                    LintIssue(
                        "WARN",
                        seg_id,
                        "LONG_MONOLOGUE",
                        f"zh-TW turn is {len(text)} chars (>105). Break into lively back-and-forth with Lukas!",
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

    required_sections = {"intro", "story_slow", "breakdown", "story_normal", "challenge"}
    missing = required_sections - sections_seen
    if missing:
        report.issues.append(
            LintIssue("WARN", "episode", "MISSING_SECTIONS", f"Missing recommended 5-act sections: {sorted(missing)}")
        )

    report.stats = {
        "total_segments": len(segments),
        "zh_tw_segments": zh_count,
        "de_de_segments": de_count,
        "story_slow_german_words": de_words_story,
        "shadowing_pauses": shadowing_count,
        "sections": sorted(sections_seen),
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
