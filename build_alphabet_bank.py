#!/usr/bin/env python3
"""
Builds and audits the permanent 30-letter German Pronunciation Bank
(`assets/audio/de_alphabet/`):
  - A–Z (26 letters) + Ä (A Umlaut), Ö (O Umlaut), Ü (U Umlaut), ß (scharfes S)
  - Synthesized INDIVIDUALLY at 48kHz 192kbps using explicit Duden Standard German IPA
    (`<phoneme alphabet="ipa" ph="...">`) on `de-DE-FlorianMultilingualNeural`
    (matching Lukas's voice actor with zero English drift and full IPA precision).
  - Individually silence-trimmed (-48 dB so fricatives F/S/H/Z are NEVER clipped),
    RMS-normalized to -18.0 dBFS, peak-safe limited, and saved with full acoustic
    metrics in `assets/audio/de_alphabet/manifest.json`.
  - Also generates sequential & confusable-pair audition reels so every single letter
    can be verified by ear before shipping.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from pydub import AudioSegment
from pydub.silence import detect_leading_silence, detect_nonsilent

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_BANK_DIR = REPO_ROOT / "assets" / "audio" / "de_alphabet"
DEFAULT_VOICE = "de-DE-ConradNeural"
DEFAULT_RATE = "-10%"
DEFAULT_PITCH = "+0%"
TARGET_RMS_DBFS = -18.0


@dataclass(frozen=True)
class LetterSpec:
    code: str            # filename key: a..z, ae, oe, ue, ss
    char: str            # canonical lowercase char: a..z, ä, ö, ü, ß
    display: str         # UI display: A..Z, Ä, Ö, Ü, ß
    spoken_label: str    # human-readable German letter name
    ipa: str             # standard Duden IPA
    ssml_inner: str      # explicit IPA SSML payload (without terminal period to prevent vocal fry)
    rate: str = DEFAULT_RATE
    pitch: str = DEFAULT_PITCH


GERMAN_ALPHABET_SPECS: list[LetterSpec] = [
    LetterSpec("a",  "a", "A", "A (Ah)",           "aː",        '<phoneme alphabet="ipa" ph="aː">A</phoneme>'),
    LetterSpec("b",  "b", "B", "B (Beh)",          "beː",       '<phoneme alphabet="ipa" ph="beː">B</phoneme>'),
    LetterSpec("c",  "c", "C", "C (Zeh)",          "tseː",      '<phoneme alphabet="ipa" ph="tseː">C</phoneme>'),
    LetterSpec("d",  "d", "D", "D (Deh)",          "deː",       '<phoneme alphabet="ipa" ph="deː">D</phoneme>'),
    LetterSpec("e",  "e", "E", "E (Eh)",           "eː",        '<phoneme alphabet="ipa" ph="eː">E</phoneme>'),
    LetterSpec("f",  "f", "F", "F (Eff)",          "ɛf",        '<phoneme alphabet="ipa" ph="ɛf">F</phoneme>'),
    LetterSpec("g",  "g", "G", "G (Geh)",          "ɡeː",       '<phoneme alphabet="ipa" ph="ɡeː">G</phoneme>'),
    LetterSpec("h",  "h", "H", "H (Hah)",          "haː",       '<phoneme alphabet="ipa" ph="haː">H</phoneme>'),
    LetterSpec("i",  "i", "I", "I (Ih)",           "iː",        '<phoneme alphabet="ipa" ph="iː">I</phoneme>'),
    LetterSpec("j",  "j", "J", "J (Jott)",         "jɔt",       '<phoneme alphabet="ipa" ph="jɔt">J</phoneme>'),
    LetterSpec("k",  "k", "K", "K (Kah)",          "kaː",       '<phoneme alphabet="ipa" ph="kaː">K</phoneme>'),
    LetterSpec("l",  "l", "L", "L (Ell)",          "ɛl",        '<phoneme alphabet="ipa" ph="ɛl">L</phoneme>'),
    LetterSpec("m",  "m", "M", "M (Emm)",          "ɛm",        '<phoneme alphabet="ipa" ph="ɛm">M</phoneme>'),
    LetterSpec("n",  "n", "N", "N (Enn)",          "ɛn",        '<phoneme alphabet="ipa" ph="ɛn">N</phoneme>'),
    LetterSpec("o",  "o", "O", "O (Oh)",           "oː",        '<phoneme alphabet="ipa" ph="oː">O</phoneme>'),
    LetterSpec("p",  "p", "P", "P (Peh)",          "peː",       '<phoneme alphabet="ipa" ph="peː">P</phoneme>'),
    LetterSpec("q",  "q", "Q", "Q (Kuh)",          "kuː",       '<phoneme alphabet="ipa" ph="kuː">Q</phoneme>'),
    LetterSpec("r",  "r", "R", "R (Err)",          "ɛʁ",        '<phoneme alphabet="ipa" ph="ɛʁ">R</phoneme>'),
    LetterSpec("s",  "s", "S", "S (Ess)",          "ɛs",        '<phoneme alphabet="ipa" ph="ɛs">S</phoneme>'),
    LetterSpec("t",  "t", "T", "T (Teh)",          "teː",       '<phoneme alphabet="ipa" ph="teː">T</phoneme>'),
    LetterSpec("u",  "u", "U", "U (Uh)",           "uː",        '<phoneme alphabet="ipa" ph="uː">U</phoneme>'),
    LetterSpec("v",  "v", "V", "V (Fau)",          "faʊ",       'Fau'),
    LetterSpec("w",  "w", "W", "W (Weh)",          "veː",       '<phoneme alphabet="ipa" ph="veː">W</phoneme>'),
    LetterSpec("x",  "x", "X", "X (Iks)",          "ɪks",       '<phoneme alphabet="ipa" ph="ɪks">X</phoneme>'),
    LetterSpec("y",  "y", "Y", "Y (Ypsilon)",      "ˈʏpsilɔn",  '<phoneme alphabet="ipa" ph="ˈʏpsilɔn">Y</phoneme>'),
    LetterSpec("z",  "z", "Z", "Z (Zett)",         "tsɛt",      '<phoneme alphabet="ipa" ph="tsɛt">Z</phoneme>'),
    LetterSpec(
        "ae", "ä", "Ä", "A Umlaut", "aː ˈʊmlaʊt",
        '<phoneme alphabet="ipa" ph="aː">A</phoneme> <phoneme alphabet="ipa" ph="ˈʊmlaʊt">Umlaut</phoneme>',
    ),
    LetterSpec(
        "oe", "ö", "Ö", "O Umlaut", "oː ˈʊmlaʊt",
        '<phoneme alphabet="ipa" ph="oː">O</phoneme> <phoneme alphabet="ipa" ph="ˈʊmlaʊt">Umlaut</phoneme>',
    ),
    LetterSpec(
        "ue", "ü", "Ü", "U Umlaut", "uː ˈʊmlaʊt",
        '<phoneme alphabet="ipa" ph="uː">U</phoneme> <phoneme alphabet="ipa" ph="ˈʊmlaʊt">Umlaut</phoneme>',
    ),
    LetterSpec(
        "ss", "ß", "ß", "scharfes S", "ˈʃaʁfəs ɛs",
        '<phoneme alphabet="ipa" ph="ˈʃaʁfəs">scharfes</phoneme> <phoneme alphabet="ipa" ph="ɛs">S</phoneme>',
    ),
]

CHAR_TO_CODE: dict[str, str] = {spec.char: spec.code for spec in GERMAN_ALPHABET_SPECS}


def build_letter_ssml(spec: LetterSpec, voice: str = DEFAULT_VOICE) -> str:
    """
    Uses comma-continuation context (`<letter>,<break time="600ms"/>und weiter.`) so neural TTS
    maintains bright, breath-supported non-final prosody with ZERO end-of-sentence vocal fry (燒聲).
    The trailing carrier ("und weiter.") is sliced off cleanly during mastering.
    """
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="de-DE">'
        f'<voice name="{xml_escape(voice)}">'
        f'<prosody rate="{xml_escape(spec.rate)}" pitch="{xml_escape(spec.pitch)}">'
        f'{spec.ssml_inner},<break time="600ms"/>und weiter.'
        "</prosody></voice></speak>"
    )


def synthesize_azure_mp3(ssml: str, *, region: str, api_key: str) -> bytes:
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    req = urllib.request.Request(
        url,
        data=ssml.encode("utf-8"),
        headers={
            "Ocp-Apim-Subscription-Key": api_key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-48khz-192kbitrate-mono-mp3",
            "User-Agent": "de-podcast-studio-alphabet-bank",
        },
        method="POST",
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < 3:
                time.sleep(2.5 * (attempt + 1))
                continue
            raise
    raise RuntimeError("Azure synthesis failed after retries")


def master_letter_clip(raw_mp3_bytes: bytes, target_dbfs: float = TARGET_RMS_DBFS) -> AudioSegment:
    """
    Studio mastering for an individual German letter clip:
    - Extracts ONLY the first island before the 600ms silence guard (discarding "und weiter.")
    - 48kHz mono -> 44.1kHz stereo (matching podcast master pipeline)
    - -48 dBFS trim threshold with generous padding so soft fricatives (F, H, S, Z) are never clipped
    - RMS normalization to -18.0 dBFS with safe -1.5 dBFS peak ceiling
    - Smooth 6ms fade-in / 16ms fade-out for clean, click-free concatenation
    """
    import io

    seg = AudioSegment.from_file(io.BytesIO(raw_mp3_bytes), format="mp3")
    seg = seg.set_frame_rate(44100).set_channels(2)

    # Slice off the trailing continuation carrier ("und weiter.") after the 600ms silence gap
    chunks = detect_nonsilent(seg, min_silence_len=350, silence_thresh=-48)
    if len(chunks) >= 2:
        # Keep everything up to the last chunk before "und weiter." (handles 2-word Umlauts cleanly)
        cs = chunks[0][0]
        ce = chunks[-2][1]
        seg = seg[max(0, cs - 18) : min(len(seg), ce + 35)]

    lead = max(0, detect_leading_silence(seg, silence_threshold=-48.0, chunk_size=5) - 18)
    trail = max(0, detect_leading_silence(seg.reverse(), silence_threshold=-48.0, chunk_size=5) - 35)
    if lead + trail < len(seg) - 50:
        seg = seg[lead : len(seg) - trail]

    if seg.dBFS != float("-inf"):
        gain = max(-12.0, min(12.0, target_dbfs - seg.dBFS))
        if seg.max_dBFS + gain > -1.5:
            gain = -1.5 - seg.max_dBFS
        seg = seg.apply_gain(gain)

    return seg.fade_in(6).fade_out(16)


def build_alphabet_bank(
    bank_dir: Path = DEFAULT_BANK_DIR,
    voice: str = DEFAULT_VOICE,
    only_codes: set[str] | None = None,
    force: bool = False,
    audition_dir: Path | None = None,
) -> dict[str, Any]:
    api_key = os.environ.get("AZURE_SPEECH_RAW_KEY", "").strip()
    region = os.environ.get("AZURE_SPEECH_REGION", "eastus").strip()
    if not api_key:
        raise RuntimeError("AZURE_SPEECH_RAW_KEY is required to build the German alphabet bank.")

    bank_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = bank_dir / "manifest.json"
    existing_letters: dict[str, Any] = {}
    if manifest_path.exists():
        try:
            existing_letters = json.loads(manifest_path.read_text(encoding="utf-8")).get("letters", {})
        except Exception:
            existing_letters = {}

    letters_meta: dict[str, Any] = dict(existing_letters)

    for spec in GERMAN_ALPHABET_SPECS:
        if only_codes and spec.code not in only_codes:
            continue
        out_path = bank_dir / f"{spec.code}.mp3"
        ssml = build_letter_ssml(spec, voice=voice)
        ssml_hash = hashlib.sha256(ssml.encode("utf-8")).hexdigest()[:16]

        prev = letters_meta.get(spec.char, {})
        if not force and out_path.exists() and prev.get("ssml_hash") == ssml_hash:
            print(f"  [cache] {spec.code:2s} ({spec.display}) -> {out_path.name}")
            continue

        raw_bytes = synthesize_azure_mp3(ssml, region=region, api_key=api_key)
        time.sleep(0.28)
        clip = master_letter_clip(raw_bytes)
        tmp = out_path.with_suffix(".tmp.mp3")
        clip.export(str(tmp), format="mp3", bitrate="192k")
        tmp.replace(out_path)

        # Re-read exported mp3 to record exact final metrics
        final_seg = AudioSegment.from_mp3(str(out_path))
        letters_meta[spec.char] = {
            "code": spec.code,
            "char": spec.char,
            "display": spec.display,
            "spoken_label": spec.spoken_label,
            "ipa": spec.ipa,
            "file": out_path.name,
            "voice": voice,
            "rate": spec.rate,
            "ssml_hash": ssml_hash,
            "duration_ms": len(final_seg),
            "rms_dbfs": round(final_seg.dBFS, 2),
            "peak_dbfs": round(final_seg.max_dBFS, 2),
            "bytes": out_path.stat().st_size,
            "audited": False,
        }
        print(
            f"  [built] {spec.code:2s} ({spec.display:2s} / {spec.ipa:12s}) "
            f"len={len(final_seg):4d}ms  rms={final_seg.dBFS:6.2f} dBFS  peak={final_seg.max_dBFS:6.2f} dBFS"
        )

    manifest = {
        "version": 1,
        "voice": voice,
        "target_rms_dbfs": TARGET_RMS_DBFS,
        "total_letters": len(GERMAN_ALPHABET_SPECS),
        "order": [s.char for s in GERMAN_ALPHABET_SPECS],
        "letters": {s.char: letters_meta[s.char] for s in GERMAN_ALPHABET_SPECS if s.char in letters_meta},
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if audition_dir is not None:
        export_audition_reels(bank_dir, audition_dir)

    return manifest


def export_audition_reels(bank_dir: Path, audition_dir: Path) -> None:
    audition_dir.mkdir(parents=True, exist_ok=True)
    gap = AudioSegment.silent(duration=450, frame_rate=44100).set_channels(2)
    pair_gap = AudioSegment.silent(duration=900, frame_rate=44100).set_channels(2)

    def load(code: str) -> AudioSegment:
        return AudioSegment.from_mp3(str(bank_dir / f"{code}.mp3")).set_frame_rate(44100).set_channels(2)

    # 1. Sequential reels A-O and P-ß
    r1 = AudioSegment.silent(duration=200, frame_rate=44100).set_channels(2)
    r2 = AudioSegment.silent(duration=200, frame_rate=44100).set_channels(2)
    for idx, spec in enumerate(GERMAN_ALPHABET_SPECS):
        clip = load(spec.code)
        if idx < 15:
            r1 += clip + gap
        else:
            r2 += clip + gap
    r1.export(str(audition_dir / "bank_01_A_to_O.mp3"), format="mp3", bitrate="192k")
    r2.export(str(audition_dir / "bank_02_P_to_SS.mp3"), format="mp3", bitrate="192k")

    # 2. Confusable pairs stress test
    pairs = [
        ["b", "p"],
        ["d", "t"],
        ["g", "k"],
        ["m", "n"],
        ["e", "i"],
        ["o", "u"],
        ["f", "v", "w"],
        ["c", "s", "z"],
        ["ae", "oe", "ue", "ss"],
    ]
    rp = AudioSegment.silent(duration=200, frame_rate=44100).set_channels(2)
    for grp in pairs:
        for i, code in enumerate(grp):
            if i > 0:
                rp += gap
            rp += load(code)
        rp += pair_gap
    rp.export(str(audition_dir / "bank_03_confusable_pairs.mp3"), format="mp3", bitrate="192k")

    # 3. Sample real words stitched purely from the 30-letter bank with exact 380ms gaps!
    word_gap = AudioSegment.silent(duration=380, frame_rate=44100).set_channels(2)
    words = ["böller", "straße", "tassenpfand", "feuerwerksverbot"]
    rw = AudioSegment.silent(duration=200, frame_rate=44100).set_channels(2)
    for w in words:
        for i, ch in enumerate(w):
            if i > 0:
                rw += word_gap
            rw += load(CHAR_TO_CODE[ch])
        rw += AudioSegment.silent(duration=1200, frame_rate=44100).set_channels(2)
    rw.export(str(audition_dir / "bank_04_sample_words.mp3"), format="mp3", bitrate="192k")
    print(f"Exported audition reels to {audition_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build & audit the 30-letter German pronunciation bank.")
    parser.add_argument("--bank-dir", default=str(DEFAULT_BANK_DIR))
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    parser.add_argument("--only", nargs="*", help="Only rebuild specific letter codes (e.g. f s z)")
    parser.add_argument("--force", action="store_true", help="Force re-synthesis even if cached")
    parser.add_argument("--audition-dir", default="", help="Optional dir to write audition reels")
    args = parser.parse_args()

    build_alphabet_bank(
        bank_dir=Path(args.bank_dir),
        voice=args.voice,
        only_codes=set(args.only) if args.only else None,
        force=args.force,
        audition_dir=Path(args.audition_dir) if args.audition_dir else None,
    )


if __name__ == "__main__":
    main()
