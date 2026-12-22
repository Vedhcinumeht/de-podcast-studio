"""
Warm Acoustic Sound Design Generator for Podcast Production.
Generates studio-quality, non-fatiguing intro/outro beds and gentle transition chimes
using additive harmonic synthesis with natural ADSR envelopes and soft stereo width.
"""
from __future__ import annotations

from pathlib import Path
import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, filtfilt


SR = 44100


def _lowpass(sig: np.ndarray, cutoff_hz: float, sr: int = SR) -> np.ndarray:
    b, a = butter(2, cutoff_hz / (0.5 * sr), btype="low")
    return filtfilt(b, a, sig, axis=0)


def _warm_epiano_note(freq: float, dur: float, amp: float = 0.25, sr: int = SR) -> np.ndarray:
    """Synthesizes a warm Rhodes / celesta-like harmonic tone (gentle, podcast-friendly)."""
    n = int(sr * dur)
    t = np.linspace(0, dur, n, endpoint=False)
    # Soft fundamental + warm 2nd & 3rd harmonics with faster decay on upper harmonics
    y = (
        1.00 * np.sin(2 * np.pi * freq * t) * np.exp(-1.6 * t)
        + 0.35 * np.sin(2 * np.pi * freq * 2 * t) * np.exp(-3.2 * t)
        + 0.12 * np.sin(2 * np.pi * freq * 3 * t) * np.exp(-5.0 * t)
        + 0.04 * np.sin(2 * np.pi * freq * 4 * t) * np.exp(-7.5 * t)
    )
    # Soft attack (12ms) and smooth release tail
    att = int(0.012 * sr)
    rel = int(min(0.15, dur * 0.25) * sr)
    env = np.ones(n)
    if att > 0 and att < n:
        env[:att] = np.linspace(0, 1, att) ** 1.5
    if rel > 0 and rel < n:
        env[-rel:] = np.linspace(1, 0, rel) ** 1.8
    return (y * env * amp).astype(np.float64)


def _place(buf: np.ndarray, note: np.ndarray, start_s: float, pan: float = 0.0, sr: int = SR) -> None:
    """Places a mono note into a stereo buffer with equal-power panning (-1..1)."""
    idx = int(start_s * sr)
    end = min(len(buf), idx + len(note))
    if idx >= len(buf) or end <= idx:
        return
    seg = note[: end - idx]
    angle = (pan + 1.0) * np.pi / 4.0
    buf[idx:end, 0] += seg * np.cos(angle)
    buf[idx:end, 1] += seg * np.sin(angle)


def _add_soft_reverb(stereo: np.ndarray, sr: int = SR) -> np.ndarray:
    """Adds subtle studio room warmth via multi-tap damped reflections."""
    out = stereo.copy()
    taps = [(0.029, 0.18), (0.047, 0.13), (0.073, 0.09), (0.113, 0.06)]
    for delay_s, gain in taps:
        d = int(delay_s * sr)
        if d < len(stereo):
            # Cross-feed channels slightly for natural stereo bloom
            out[d:, 0] += stereo[:-d, 1] * gain
            out[d:, 1] += stereo[:-d, 0] * gain
    return _lowpass(out, 6500.0, sr)


def _save_wav(path: Path, stereo: np.ndarray, peak_db: float = -6.0, sr: int = SR) -> None:
    peak = np.max(np.abs(stereo)) + 1e-9
    target = 10 ** (peak_db / 20.0)
    norm = np.clip(stereo * (target / peak), -0.99, 0.99)
    pcm = (norm * 32767.0).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(str(path), sr, pcm)


def generate_intro_jingle(out_path: Path) -> None:
    """Warm, inviting 6.5s Easy-German-inspired acoustic intro jingle (Fmaj7 -> Dm7 -> Bbmaj7 -> C9)."""
    dur = 6.5
    buf = np.zeros((int(SR * dur), 2), dtype=np.float64)

    # Gentle arpeggiated warm chords in F major (cozy winter coffeehouse vibe)
    chords = [
        # (start_time, notes_hz, pan_spread)
        (0.05, [174.61, 220.00, 261.63, 329.63, 440.00], -0.25),  # Fmaj7
        (1.55, [146.83, 220.00, 261.63, 349.23, 523.25], 0.25),   # Dm7
        (3.05, [233.08, 293.66, 349.23, 440.00, 587.33], -0.20),  # Bbmaj7
        (4.45, [130.81, 261.63, 329.63, 392.00, 523.25], 0.15),   # Cadd9 resolve
    ]
    for start, freqs, pan in chords:
        for i, f in enumerate(freqs):
            note = _warm_epiano_note(f, dur=1.85 if start < 4.0 else 2.0, amp=0.16 if i == 0 else 0.11)
            _place(buf, note, start + i * 0.085, pan=pan + (i - 2) * 0.12)

    # Light melodic twinkle on top
    melody = [
        (0.40, 659.25, 0.45),  # E5
        (0.85, 587.33, 0.45),  # D5
        (1.25, 523.25, 0.55),  # C5
        (2.05, 698.46, 0.50),  # F5
        (2.55, 659.25, 0.50),  # E5
        (3.55, 587.33, 0.45),  # D5
        (4.00, 659.25, 0.45),  # E5
        (4.65, 523.25, 1.50),  # C5
    ]
    for t0, f, d in melody:
        _place(buf, _warm_epiano_note(f, dur=d, amp=0.12), t0, pan=0.1)

    buf = _add_soft_reverb(buf)
    # Smooth fade-out tail so voice can enter naturally over the tail
    fade_len = int(1.6 * SR)
    buf[-fade_len:, 0] *= np.linspace(1.0, 0.0, fade_len) ** 1.5
    buf[-fade_len:, 1] *= np.linspace(1.0, 0.0, fade_len) ** 1.5
    _save_wav(out_path, buf, peak_db=-10.0)


def generate_outro_jingle(out_path: Path) -> None:
    """Cozy 5.0s closing jingle resolving warmly to Fmaj9."""
    dur = 5.0
    buf = np.zeros((int(SR * dur), 2), dtype=np.float64)
    chords = [
        (0.05, [233.08, 293.66, 349.23, 440.00], -0.2),  # Bbmaj7
        (1.30, [130.81, 261.63, 329.63, 392.00], 0.2),   # C
        (2.50, [174.61, 261.63, 329.63, 392.00, 440.00], 0.0),  # Fmaj9
    ]
    for start, freqs, pan in chords:
        for i, f in enumerate(freqs):
            note = _warm_epiano_note(f, dur=2.2, amp=0.15 if i == 0 else 0.11)
            _place(buf, note, start + i * 0.09, pan=pan + (i - 2) * 0.1)
    buf = _add_soft_reverb(buf)
    fade_len = int(1.4 * SR)
    buf[-fade_len:, 0] *= np.linspace(1.0, 0.0, fade_len) ** 1.6
    buf[-fade_len:, 1] *= np.linspace(1.0, 0.0, fade_len) ** 1.6
    _save_wav(out_path, buf, peak_db=-11.0)


def generate_section_chime(out_path: Path, variant: str = "story") -> None:
    """Gentle 2- or 3-note acoustic cue distinguishing podcast sections."""
    if variant == "story_slow":
        # Ascending gentle 3-note chime (F4 -> A4 -> C5) = "Listening time begins!"
        notes = [(0.02, 349.23, 0.7), (0.16, 440.00, 0.75), (0.30, 523.25, 1.15)]
        dur = 1.55
    elif variant == "breakdown":
        # Warm 2-note step (C5 -> A4) = "Let's unpack this together"
        notes = [(0.02, 523.25, 0.65), (0.18, 440.00, 0.95)]
        dur = 1.25
    elif variant == "story_normal":
        # Brighter ascending 3-note (F4 -> C5 -> F5) = "Full speed replay!"
        notes = [(0.02, 349.23, 0.65), (0.14, 523.25, 0.70), (0.26, 698.46, 1.15)]
        dur = 1.50
    elif variant == "challenge":
        # Playful rising fifth (D5 -> A5) = "Your turn to speak!"
        notes = [(0.02, 587.33, 0.55), (0.16, 880.00, 0.95)]
        dur = 1.20
    else:
        # Very soft single marimba tap for shadowing prompt
        notes = [(0.01, 523.25, 0.35)]
        dur = 0.45

    buf = np.zeros((int(SR * dur), 2), dtype=np.float64)
    for t0, f, d in notes:
        _place(buf, _warm_epiano_note(f, dur=d, amp=0.18), t0, pan=0.0)
    buf = _add_soft_reverb(buf)
    _save_wav(out_path, buf, peak_db=-14.0 if variant != "shadow_tap" else -19.0)


def ensure_all_assets(assets_dir: Path) -> dict[str, Path]:
    assets_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "intro": assets_dir / "intro_jingle.wav",
        "outro": assets_dir / "outro_jingle.wav",
        "story_slow": assets_dir / "chime_story_slow.wav",
        "breakdown": assets_dir / "chime_breakdown.wav",
        "story_normal": assets_dir / "chime_story_normal.wav",
        "challenge": assets_dir / "chime_challenge.wav",
        "shadow_tap": assets_dir / "chime_shadow_tap.wav",
    }
    generate_intro_jingle(paths["intro"])
    generate_outro_jingle(paths["outro"])
    for var in ("story_slow", "breakdown", "story_normal", "challenge", "shadow_tap"):
        generate_section_chime(paths[var], var)
    return paths


if __name__ == "__main__":
    ensure_all_assets(Path(__file__).parent / "assets")
    print("Generated all acoustic podcast assets.")
