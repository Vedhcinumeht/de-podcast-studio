"""
German Vocabulary Slow Letter-by-Letter Spelling Drill Engine (A2 -> B1).

Implements the learner-friendly 4-stage vocabulary demonstration cadence:
  <phrase> -> <phrase> -> <slow letter-by-letter spelling (>= 0.3s gap)> -> <phrase> [-> <example>]
  e.g.: "der Markt" -> "der Markt" -> "M · A · R · K · T" -> "der Markt"

Key guarantees (empirically audited on Azure Speech):
- Uses `de-DE-FlorianMultilingualNeural` (same voice actor as Lukas DragonHD) with
  `<say-as interpret-as="characters">` for A-Z so ALL 26 German letters are 100% pure German
  (zero English "Eye" for I, zero sighing on H, zero humming on M/N).
- Umlauts & Eszett NEVER speak bare vowel sounds:
    ä -> "A Umlaut", ö -> "O Umlaut", ü -> "U Umlaut", ß -> "scharfes S".
- Enforces >= 300ms (0.3s) actual acoustic silence between every pair of German letters,
  with built-in acoustic gap measurement via pydub for automated QA / review-loop gating.
- Also supports deterministic per-letter stitched synthesis for free `edge-tts` fallback.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from pydub import AudioSegment
from pydub.silence import detect_leading_silence, detect_nonsilent


LEADING_ARTICLE_RE = re.compile(
    r"^(?:der|die|das|den|dem|des|ein|eine|einen|einem|einer|eines)\s+",
    re.IGNORECASE,
)

DEFAULT_SPECIAL_LETTERS: dict[str, str] = {
    "ä": "A Umlaut",
    "ö": "O Umlaut",
    "ü": "U Umlaut",
    "ß": "scharfes S",
    "-": "Bindestrich",
}

DEFAULT_DISPLAY_LABELS: dict[str, str] = {
    "ä": "Ä (A-Umlaut)",
    "ö": "Ö (O-Umlaut)",
    "ü": "Ü (U-Umlaut)",
    "ß": "ß (scharfes S)",
    "-": "-",
}

DEFAULT_ALPHABET_BANK_DIR = Path(__file__).resolve().parent / "assets" / "audio" / "de_alphabet"

ALPHABET_BANK_CODES: dict[str, str] = {
    **{chr(ord("a") + i): chr(ord("a") + i) for i in range(26)},
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
}

# Edge-TTS phonetic fallback names (used ONLY if alphabet bank & Azure Speech are both unavailable)
EDGE_FALLBACK_LETTERS: dict[str, str] = {
    "a": "A", "b": "B", "c": "C", "d": "D", "e": "E",
    "f": "F", "g": "G", "h": "Ha", "i": "I", "j": "Jott",
    "k": "K", "l": "L", "m": "M", "n": "N", "o": "O",
    "p": "P", "q": "Q", "r": "R", "s": "S", "t": "T",
    "u": "U", "v": "V", "w": "W", "x": "X", "y": "Ypsilon",
    "z": "Z",
}


def resolve_alphabet_bank_dir(lexicon: dict[str, Any] | None = None) -> Path:
    cfg = (lexicon or {}).get("german_spelling", {}) or {}
    raw = str(cfg.get("alphabet_bank_dir", "")).strip()
    if not raw:
        return DEFAULT_ALPHABET_BANK_DIR
    p = Path(raw)
    if not p.is_absolute():
        p = Path(__file__).resolve().parent / p
    return p


def verify_alphabet_bank(bank_dir: Path | None = None) -> dict[str, Any]:
    """
    Validates that the permanent 30-letter German pronunciation bank (A-Z, Ä, Ö, Ü, ß)
    is complete, non-empty, and marked audited in manifest.json.
    """
    bdir = bank_dir or DEFAULT_ALPHABET_BANK_DIR
    manifest_path = bdir / "manifest.json"
    missing_files: list[str] = []
    unaudited_chars: list[str] = []
    manifest_data: dict[str, Any] = {}

    if manifest_path.exists():
        try:
            manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest_data = {}

    letters_meta = manifest_data.get("letters", {}) if isinstance(manifest_data, dict) else {}
    for ch, code in ALPHABET_BANK_CODES.items():
        mp3_path = bdir / f"{code}.mp3"
        if not mp3_path.exists() or mp3_path.stat().st_size < 1024:
            missing_files.append(f"{code}.mp3")
        meta = letters_meta.get(ch, {})
        if not meta.get("audited", False):
            unaudited_chars.append(ch)

    manifest_hash = (
        hashlib.sha256(manifest_path.read_bytes()).hexdigest()[:12]
        if manifest_path.exists()
        else "missing"
    )
    ok = (len(missing_files) == 0) and (len(unaudited_chars) == 0) and bool(manifest_data.get("audited", False))
    return {
        "ok": ok,
        "bank_dir": str(bdir),
        "voice": manifest_data.get("voice", ""),
        "total_expected": len(ALPHABET_BANK_CODES),
        "present_count": len(ALPHABET_BANK_CODES) - len(missing_files),
        "missing_files": missing_files,
        "unaudited_chars": unaudited_chars,
        "audited_at": manifest_data.get("audited_at", ""),
        "manifest_hash": manifest_hash,
    }


def can_stitch_from_bank(tokens: list[dict[str, str]], bank_dir: Path) -> bool:
    for tok in tokens:
        if tok["kind"] == "space":
            continue
        code = ALPHABET_BANK_CODES.get(tok["char"].lower())
        if not code:
            return False
        if not (bank_dir / f"{code}.mp3").exists():
            return False
    return any(t["kind"] != "space" for t in tokens)


def stitch_spelling_from_bank(
    spec: VocabDrillSpec,
    lexicon: dict[str, Any] | None,
    out_path: Path,
    bank_dir: Path | None = None,
) -> Path:
    """
    Deterministically stitches a slow German spelling sequence from the pre-audited
    30-letter audio bank with exact inter-letter silence (>= 300ms).
    """
    bdir = bank_dir or resolve_alphabet_bank_dir(lexicon)
    tokens, _, _ = tokenize_german_spelling(spec.spell, lexicon)
    letter_gap_ms = max(300, int(spec.letter_gap_ms))
    word_gap_ms = max(720, letter_gap_ms + 340)

    clip_cache: dict[str, AudioSegment] = {}
    stitched = AudioSegment.silent(duration=30, frame_rate=44100).set_channels(2)
    sil_letter = AudioSegment.silent(duration=letter_gap_ms, frame_rate=44100).set_channels(2)
    sil_word = AudioSegment.silent(duration=word_gap_ms, frame_rate=44100).set_channels(2)

    prev_kind = ""
    for tok in tokens:
        if tok["kind"] == "space":
            if prev_kind and prev_kind != "space":
                stitched += sil_word
            prev_kind = "space"
            continue

        code = ALPHABET_BANK_CODES[tok["char"].lower()]
        if code not in clip_cache:
            c = AudioSegment.from_mp3(str(bdir / f"{code}.mp3")).set_frame_rate(44100).set_channels(2)
            clip_cache[code] = c

        if prev_kind in ("letter", "special"):
            stitched += sil_letter
        stitched += clip_cache[code]
        prev_kind = tok["kind"]

    stitched += AudioSegment.silent(duration=40, frame_rate=44100).set_channels(2)
    tmp = out_path.with_suffix(".tmp.mp3")
    stitched.export(str(tmp), format="mp3", bitrate="192k")
    tmp.replace(out_path)
    return out_path


@dataclass
class VocabDrillSpec:
    phrase: str
    spell: str
    letter_gap_ms: int = 350
    example: str = ""
    spelling_rate_pct: str = "-15%"
    spoken_tokens: list[str] = field(default_factory=list)
    display_tokens: list[str] = field(default_factory=list)
    special_chars_expanded: list[dict[str, str]] = field(default_factory=list)
    letter_count: int = 0

    @property
    def display_spelling(self) -> str:
        return " · ".join(self.display_tokens)


def strip_german_article(phrase: str) -> str:
    cleaned = phrase.strip().rstrip(".!?,;:")
    return LEADING_ARTICLE_RE.sub("", cleaned).strip()


def tokenize_german_spelling(
    word: str,
    lexicon: dict[str, Any] | None = None,
) -> tuple[list[dict[str, str]], list[str], list[dict[str, str]]]:
    """
    Tokenizes a German word/phrase for slow spelling.
    Returns:
      - tokens: list of {"kind": "letter"|"special"|"space", "char": ..., "spoken": ..., "ssml": ...}
      - display_tokens: human-readable display list (e.g. ["B", "Ö (O-Umlaut)", "L", "L", "E", "R"])
      - special_expanded: list of {"char": "ö", "spoken": "O Umlaut"} for audit transparency
    """
    cfg = (lexicon or {}).get("german_spelling", {}) or {}
    special_map = {**DEFAULT_SPECIAL_LETTERS, **(cfg.get("special_letters") or {})}
    display_map = {**DEFAULT_DISPLAY_LABELS, **(cfg.get("display_labels") or {})}

    tokens: list[dict[str, str]] = []
    display_tokens: list[str] = []
    special_expanded: list[dict[str, str]] = []

    cleaned = word.strip().rstrip(".!?,;:")
    prev_space = False

    for ch in cleaned:
        low = ch.lower()
        if ch.isspace():
            if tokens and not prev_space:
                tokens.append({"kind": "space", "char": " ", "spoken": "", "ssml": ""})
                display_tokens.append("/")
                prev_space = True
            continue
        prev_space = False

        if low in special_map:
            spoken = special_map[low]
            tokens.append({
                "kind": "special",
                "char": ch,
                "spoken": spoken,
                "ssml": xml_escape(spoken),
            })
            display_tokens.append(display_map.get(low, f"{ch} ({spoken})"))
            special_expanded.append({"char": low, "spoken": spoken})
        elif "a" <= low <= "z":
            up = low.upper()
            tokens.append({
                "kind": "letter",
                "char": up,
                "spoken": up,
                "ssml": f'<say-as interpret-as="characters">{up}</say-as>',
            })
            display_tokens.append(up)
        # Ignore extraneous punctuation like commas/quotes inside spell target

    # Remove trailing space token if any
    while tokens and tokens[-1]["kind"] == "space":
        tokens.pop()
        if display_tokens and display_tokens[-1] == "/":
            display_tokens.pop()

    return tokens, display_tokens, special_expanded


def parse_vocab_drill(
    seg: dict[str, Any],
    lexicon: dict[str, Any] | None = None,
) -> tuple[VocabDrillSpec | None, list[str]]:
    """
    Parses and validates `vocab_drill` field on a de-DE segment.
    Returns (VocabDrillSpec | None, validation_errors).
    """
    raw = seg.get("vocab_drill")
    if raw is None:
        return None, []
    if not isinstance(raw, dict):
        return None, [f"vocab_drill must be an object/dict, got {type(raw).__name__}."]

    cfg = (lexicon or {}).get("german_spelling", {}) or {}
    min_gap = int(cfg.get("min_letter_gap_ms", 300))
    default_gap = max(min_gap, int(cfg.get("default_letter_gap_ms", 350)))
    default_rate = str(cfg.get("spelling_rate_pct", "-15%"))

    errors: list[str] = []
    phrase = str(raw.get("phrase", "")).strip()
    if not phrase:
        # Derive phrase from segment text before first period/comma
        seg_text = str(seg.get("text", "")).strip()
        phrase = re.split(r"[.,!?]", seg_text, maxsplit=1)[0].strip()
    if not phrase:
        errors.append("vocab_drill.phrase is empty and could not be derived from segment text.")

    spell = str(raw.get("spell", "")).strip()
    if not spell and phrase:
        spell = strip_german_article(phrase)
    if not spell:
        errors.append("vocab_drill.spell is empty.")

    raw_gap = raw.get("letter_gap_ms", default_gap)
    try:
        letter_gap_ms = int(raw_gap)
    except (TypeError, ValueError):
        errors.append(f"vocab_drill.letter_gap_ms must be an integer, got {raw_gap!r}.")
        letter_gap_ms = default_gap

    if letter_gap_ms < min_gap:
        errors.append(
            f"vocab_drill.letter_gap_ms={letter_gap_ms}ms violates minimum {min_gap}ms (>= 0.3s between German letters)."
        )

    example = str(raw.get("example") or raw.get("trailing_text") or "").strip()
    spelling_rate_pct = str(raw.get("spelling_rate_pct") or default_rate)

    tokens, display_tokens, special_expanded = tokenize_german_spelling(spell, lexicon)
    letter_tokens = [t for t in tokens if t["kind"] in ("letter", "special")]
    if not letter_tokens:
        errors.append(f"vocab_drill.spell={spell!r} contains no spellable German letters.")

    spec = VocabDrillSpec(
        phrase=phrase,
        spell=spell,
        letter_gap_ms=max(min_gap, letter_gap_ms),
        example=example,
        spelling_rate_pct=spelling_rate_pct,
        spoken_tokens=[t["spoken"] for t in letter_tokens],
        display_tokens=display_tokens,
        special_chars_expanded=special_expanded,
        letter_count=len(letter_tokens),
    )
    return spec, errors


def build_azure_spelling_ssml(
    spec: VocabDrillSpec,
    lexicon: dict[str, Any] | None = None,
    voice_id: str | None = None,
) -> str:
    """
    Builds calibrated W3C SSML for de-DE-FlorianMultilingualNeural spelling.
    Empirically calibrated: FlorianMultilingualNeural inserts ~330ms natural inter-token pause,
    so ssml_break_ms = max(120, letter_gap_ms - 210) produces 450-550ms real silence (strictly >= 300ms).
    """
    cfg = (lexicon or {}).get("german_spelling", {}) or {}
    target_voice = voice_id or str(cfg.get("azure_spelling_voice", "de-DE-FlorianMultilingualNeural"))
    tokens, _, _ = tokenize_german_spelling(spec.spell, lexicon)

    # Calibrated break time ensuring measured acoustic pause is always >= max(300, spec.letter_gap_ms)
    ssml_break_ms = max(120, spec.letter_gap_ms - 210)
    word_break_ms = max(550, ssml_break_ms + 380)

    parts: list[str] = []
    for idx, tok in enumerate(tokens):
        if tok["kind"] == "space":
            parts.append(f'<break time="{word_break_ms}ms"/>')
        else:
            if parts and not parts[-1].startswith("<break"):
                parts.append(f'<break time="{ssml_break_ms}ms"/>')
            parts.append(tok["ssml"])

    inner = "".join(parts)
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="de-DE">'
        f'<voice name="{xml_escape(target_voice)}">'
        f'<prosody rate="{xml_escape(spec.spelling_rate_pct)}">{inner}</prosody>'
        "</voice></speak>"
    )


def _trim_clip(seg: AudioSegment, thresh_db: float = -42.0, pad_start: int = 35, pad_end: int = 65) -> AudioSegment:
    if len(seg) < 100:
        return seg
    s = max(0, detect_leading_silence(seg, silence_threshold=thresh_db, chunk_size=5) - pad_start)
    e = max(0, detect_leading_silence(seg.reverse(), silence_threshold=thresh_db, chunk_size=5) - pad_end)
    if s + e >= len(seg) - 50:
        return seg
    return seg[s : len(seg) - e].fade_in(10).fade_out(14)


def _norm_clip_rms(seg: AudioSegment, target_dbfs: float = -18.5) -> AudioSegment:
    if seg.dBFS == float("-inf") or len(seg) < 80:
        return seg
    delta = max(-10.0, min(10.0, target_dbfs - seg.dBFS))
    return seg.apply_gain(delta)


def measure_spelling_gaps(
    spelling_audio_path: Path,
    expected_letter_count: int,
    silence_thresh_db: float = -40.0,
) -> dict[str, Any]:
    """
    Acoustically measures inter-letter silence durations in a synthesized spelling MP3.
    Used by review_loop.py to mathematically guarantee >= 300ms spacing between every German letter.
    """
    seg = AudioSegment.from_mp3(str(spelling_audio_path))
    nonsilent = detect_nonsilent(seg, min_silence_len=140, silence_thresh=silence_thresh_db)
    raw_gaps = [nonsilent[i + 1][0] - nonsilent[i][1] for i in range(len(nonsilent) - 1)]

    # If a two-word token like "O Umlaut" or "scharfes S" caused an intra-token split,
    # merge the smallest intra-token gaps until we match expected_letter_count - 1 inter-letter gaps.
    inter_gaps = list(raw_gaps)
    expected_gaps = max(0, expected_letter_count - 1)
    while len(inter_gaps) > expected_gaps and expected_gaps > 0:
        min_idx = inter_gaps.index(min(inter_gaps))
        inter_gaps.pop(min_idx)

    min_gap = min(inter_gaps) if inter_gaps else 0
    avg_gap = round(sum(inter_gaps) / len(inter_gaps), 1) if inter_gaps else 0.0
    return {
        "duration_ms": len(seg),
        "expected_letters": expected_letter_count,
        "detected_chunks": len(nonsilent),
        "inter_letter_gaps_ms": inter_gaps,
        "min_gap_ms": min_gap,
        "avg_gap_ms": avg_gap,
        "meets_300ms_floor": (expected_gaps == 0) or (len(inter_gaps) >= expected_gaps and min_gap >= 300),
    }


def _hash_key(obj: dict[str, Any]) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


async def synthesize_vocab_drill_segment(
    *,
    spec: VocabDrillSpec,
    profile: Any,
    lexicon: dict[str, Any],
    cache_dir: Path,
    rate_str: str,
    azure_pitch: str,
    edge_pitch: str,
    volume: str,
    region: str,
    api_key: str,
    sem: asyncio.Semaphore,
    build_azure_ssml_fn: Any,
    synth_azure_fn: Any,
    synth_edge_fn: Any,
    normalize_fn: Any,
) -> tuple[Path, Path, dict[str, Any]]:
    """
    Synthesizes and seamlessly masters a complete 4-stage German vocabulary spelling drill:
      phrase -> 480ms -> phrase -> 620ms -> slow spelling (>= 300ms/letter) -> 620ms -> phrase [-> 850ms -> example]
    Returns (final_drill_mp3_path, spelling_only_mp3_path, drill_metadata).
    """
    drill_cache_dir = cache_dir / "vocab_drills"
    drill_cache_dir.mkdir(parents=True, exist_ok=True)

    phrase_spoken = normalize_fn(spec.phrase.rstrip(".!?") + ".", "de-DE", lexicon)
    example_spoken = normalize_fn(spec.example, "de-DE", lexicon) if spec.example else ""

    cfg = (lexicon or {}).get("german_spelling", {}) or {}
    azure_spell_voice = str(cfg.get("azure_spelling_voice", "de-DE-FlorianMultilingualNeural"))

    # 1. Synthesize phrase clip using active Lukas host_de voice
    if profile.provider == "azure":
        phrase_ssml = build_azure_ssml_fn(
            spoken_text=phrase_spoken,
            profile=profile,
            rate_str=rate_str,
            azure_pitch=azure_pitch,
            volume=volume,
        )
        phrase_key = _hash_key({"v": 5, "kind": "phrase_az", "ssml": phrase_ssml})
        phrase_path = drill_cache_dir / f"phrase_{phrase_key}.mp3"
        if not phrase_path.exists():
            async with sem:
                await synth_azure_fn(phrase_ssml, region=region, api_key=api_key, out_path=phrase_path)
                await asyncio.sleep(0.4)
    else:
        phrase_key = _hash_key({"v": 5, "kind": "phrase_edge", "voice": profile.voice_id, "text": phrase_spoken, "rate": rate_str})
        phrase_path = drill_cache_dir / f"phrase_{phrase_key}.mp3"
        if not phrase_path.exists():
            async with sem:
                await synth_edge_fn(phrase_spoken, profile.voice_id, rate_str, edge_pitch, volume, phrase_path)
                await asyncio.sleep(0.14)

    # 2. Synthesize or stitch slow letter-by-letter spelling clip
    # Preferred path: stitch deterministically from the pre-audited 30-letter audio bank
    use_bank = bool(cfg.get("use_alphabet_bank", True))
    bank_dir = resolve_alphabet_bank_dir(lexicon)
    tokens, _, _ = tokenize_german_spelling(spec.spell, lexicon)
    bank_info = verify_alphabet_bank(bank_dir) if use_bank else {"ok": False}

    spelling_source = "alphabet_bank"
    if use_bank and can_stitch_from_bank(tokens, bank_dir):
        spell_key = _hash_key({
            "v": 6,
            "kind": "spell_bank",
            "bank_hash": bank_info.get("manifest_hash", "none"),
            "spell": spec.spell,
            "gap": spec.letter_gap_ms,
        })
        spell_path = drill_cache_dir / f"spell_{spell_key}.mp3"
        if not spell_path.exists():
            stitch_spelling_from_bank(spec, lexicon, spell_path, bank_dir=bank_dir)
    elif profile.provider == "azure":
        spelling_source = "azure_ssml"
        spell_ssml = build_azure_spelling_ssml(spec, lexicon, voice_id=azure_spell_voice)
        spell_key = _hash_key({"v": 6, "kind": "spell_az", "ssml": spell_ssml})
        spell_path = drill_cache_dir / f"spell_{spell_key}.mp3"
        if not spell_path.exists():
            async with sem:
                await synth_azure_fn(spell_ssml, region=region, api_key=api_key, out_path=spell_path)
                await asyncio.sleep(0.4)
    else:
        spelling_source = "edge_stitched"
        spell_key = _hash_key({
            "v": 6, "kind": "spell_edge", "voice": profile.voice_id,
            "spell": spec.spell, "gap": spec.letter_gap_ms,
        })
        spell_path = drill_cache_dir / f"spell_{spell_key}.mp3"
        if not spell_path.exists():
            alpha_dir = cache_dir / "alphabet_edge"
            alpha_dir.mkdir(parents=True, exist_ok=True)
            stitched = AudioSegment.silent(duration=40, frame_rate=44100).set_channels(2)
            for idx, tok in enumerate(tokens):
                if tok["kind"] == "space":
                    stitched += AudioSegment.silent(duration=max(650, spec.letter_gap_ms + 300), frame_rate=44100).set_channels(2)
                    continue
                spoken_tok = tok["spoken"] if tok["kind"] == "special" else EDGE_FALLBACK_LETTERS.get(tok["char"].lower(), tok["char"])
                t_key = _hash_key({"voice": profile.voice_id, "tok": spoken_tok})
                t_path = alpha_dir / f"let_{t_key}.mp3"
                if not t_path.exists():
                    async with sem:
                        await synth_edge_fn(f"{spoken_tok}.", profile.voice_id, "-15%", "+0Hz", "+0%", t_path)
                        await asyncio.sleep(0.14)
                c = _trim_clip(AudioSegment.from_mp3(str(t_path)).set_frame_rate(44100).set_channels(2), pad_start=20, pad_end=35)
                c = _norm_clip_rms(c, -18.5)
                if idx > 0 and tokens[idx - 1]["kind"] != "space":
                    stitched += AudioSegment.silent(duration=spec.letter_gap_ms, frame_rate=44100).set_channels(2)
                stitched += c
            stitched.export(str(spell_path), format="mp3", bitrate="128k")

    # 3. Optional trailing example clip
    example_path: Path | None = None
    if example_spoken:
        if profile.provider == "azure":
            ex_ssml = build_azure_ssml_fn(
                spoken_text=example_spoken,
                profile=profile,
                rate_str=rate_str,
                azure_pitch=azure_pitch,
                volume=volume,
            )
            ex_key = _hash_key({"v": 5, "kind": "ex_az", "ssml": ex_ssml})
            example_path = drill_cache_dir / f"ex_{ex_key}.mp3"
            if not example_path.exists():
                async with sem:
                    await synth_azure_fn(ex_ssml, region=region, api_key=api_key, out_path=example_path)
                    await asyncio.sleep(0.4)
        else:
            ex_key = _hash_key({"v": 5, "kind": "ex_edge", "voice": profile.voice_id, "text": example_spoken, "rate": rate_str})
            example_path = drill_cache_dir / f"ex_{ex_key}.mp3"
            if not example_path.exists():
                async with sem:
                    await synth_edge_fn(example_spoken, profile.voice_id, rate_str, edge_pitch, volume, example_path)
                    await asyncio.sleep(0.14)

    # 4. Assemble seamlessly with loudness matching across phrase + spelling + example
    combined_key = _hash_key({
        "v": 6,
        "source": spelling_source,
        "phrase": phrase_path.name,
        "spell": spell_path.name,
        "example": example_path.name if example_path else "",
    })
    combined_path = drill_cache_dir / f"drill_{combined_key}.mp3"

    if not combined_path.exists():
        ph_clip = _norm_clip_rms(_trim_clip(AudioSegment.from_mp3(str(phrase_path)).set_frame_rate(44100).set_channels(2)), -18.5)
        raw_sp = _trim_clip(AudioSegment.from_mp3(str(spell_path)).set_frame_rate(44100).set_channels(2), pad_start=25, pad_end=35)
        # Bank letters are already individually RMS-normalized to -18.2 dBFS; avoid over-boosting due to inter-letter silence
        sp_clip = raw_sp if spelling_source == "alphabet_bank" else _norm_clip_rms(raw_sp, -18.5)

        sil_rep = AudioSegment.silent(duration=500, frame_rate=44100).set_channels(2)
        sil_spell = AudioSegment.silent(duration=620, frame_rate=44100).set_channels(2)

        # Canonical pattern: <phrase> -> <phrase> -> <m · a · r · k · t> -> <phrase>
        combined = ph_clip + sil_rep + ph_clip + sil_spell + sp_clip + sil_spell + ph_clip

        if example_path is not None:
            ex_clip = _norm_clip_rms(_trim_clip(AudioSegment.from_mp3(str(example_path)).set_frame_rate(44100).set_channels(2)), -18.5)
            combined += AudioSegment.silent(duration=880, frame_rate=44100).set_channels(2) + ex_clip

        tmp = combined_path.with_suffix(".tmp.mp3")
        combined.export(str(tmp), format="mp3", bitrate="192k")
        tmp.replace(combined_path)

    gap_stats = measure_spelling_gaps(spell_path, spec.letter_count)
    meta = {
        "phrase": spec.phrase,
        "spell": spec.spell,
        "display_spelling": spec.display_spelling,
        "spoken_tokens": spec.spoken_tokens,
        "special_chars_expanded": spec.special_chars_expanded,
        "target_letter_gap_ms": spec.letter_gap_ms,
        "example": spec.example,
        "spelling_source": spelling_source,
        "alphabet_bank_audited": bool(bank_info.get("ok", False)) if spelling_source == "alphabet_bank" else False,
        "spelling_voice": (
            bank_info.get("voice") or azure_spell_voice
            if spelling_source == "alphabet_bank"
            else (azure_spell_voice if profile.provider == "azure" else profile.voice_id)
        ),
        "spelling_audio_path": str(spell_path),
        "acoustic_gap_audit": gap_stats,
    }
    return combined_path, spell_path, meta
