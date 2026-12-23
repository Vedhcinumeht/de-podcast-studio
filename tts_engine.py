"""
Pluggable Monolingual-Locked Expressive TTS Engine supporting:
1. Azure Speech Service (Default when AZURE_SPEECH_RAW_KEY is set):
   - Next-gen Dragon LLM / DragonHD / MAI-Voice-2.1 voices at 48kHz broadcast quality
   - Full W3C SSML support:
     * <prosody contour="..."> for explicit rising question intonation (e.g. "okay?")
     * <mstts:express-as style="..."> for style-capable voices
     * Tonal-safe Chinese synthesis (NEVER shifts pitch on tonal Mandarin!)
   - Polite concurrency & HTTP 429 exponential backoff for Azure Free F0 / S0 tiers
2. Free edge-tts fallback (no API key required)
3. Pure content-hash caching (v4) across providers
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import edge_tts

from de_spelling import parse_vocab_drill, synthesize_vocab_drill_segment
from linter import normalize_for_tts
from zh_pronunciation import resolve_zh_pronunciation

try:
    from opencc import OpenCC
    _T2S = OpenCC("t2s")
except Exception:
    _T2S = None


@dataclass
class VoiceProfile:
    voice_id: str
    lang: str
    provider: str = "azure"          # "azure" | "edge"
    default_rate: float = 1.0
    pitch: str = "+0Hz"
    convert_t2s: bool = False        # Only for zh-CN voices so Traditional '怎麼' isn't misread
    supports_styles: bool = False    # True only if voice supports <mstts:express-as>
    wrap_lang_tag: bool = False      # True for multilingual en-US voices speaking zh-TW
    ssml_lang: str | None = None     # Override xml:lang on <speak> if needed


# Expressive mood presets:
# - German (A2->B1 learner calibrated): subtle pitch/volume contours; NEVER speeds up German!
# - Chinese (tonal): strictly NO pitch shift, gentle rate & volume dynamics only
MOOD_PRESETS: dict[str, dict[str, Any]] = {
    "neutral":          {"rate_delta":  0.00, "pitch": "+0Hz", "azure_pitch": "+0%", "volume": "+0%", "style": None},
    "chat":             {"rate_delta":  0.00, "pitch": "+2Hz", "azure_pitch": "+1%", "volume": "+0%", "style": "cheerful"},
    "excited":          {"rate_delta":  0.01, "pitch": "+4Hz", "azure_pitch": "+3%", "volume": "+3%", "style": "excited"},
    "shocked":          {"rate_delta":  0.01, "pitch": "+6Hz", "azure_pitch": "+4%", "volume": "+4%", "style": "surprised"},
    "curious":          {"rate_delta":  0.00, "pitch": "+3Hz", "azure_pitch": "+2%", "volume": "+0%", "style": "curious"},
    "warm":             {"rate_delta": -0.02, "pitch": "-2Hz", "azure_pitch": "-1%", "volume": "-1%", "style": "empathetic"},
    "aside":            {"rate_delta": -0.02, "pitch": "-3Hz", "azure_pitch": "-2%", "volume": "-2%", "style": "gentle"},
    "story_lively":     {"rate_delta":  0.00, "pitch": "+2Hz", "azure_pitch": "+2%", "volume": "+1%", "style": "cheerful"},
    "story_amazed":     {"rate_delta":  0.00, "pitch": "+4Hz", "azure_pitch": "+3%", "volume": "+2%", "style": "excited"},
    "story_ironic":     {"rate_delta": -0.02, "pitch": "-2Hz", "azure_pitch": "-2%", "volume": "-1%", "style": "confused"},
    "slow_clear":       {"rate_delta":  0.00, "pitch": "-1Hz", "azure_pitch": "+0%", "volume": "+0%", "style": None},
    "slow_expressive":  {"rate_delta":  0.00, "pitch": "+2Hz", "azure_pitch": "+1%", "volume": "+1%", "style": "cheerful"},
    "slow_ironic":      {"rate_delta":  0.00, "pitch": "-2Hz", "azure_pitch": "-2%", "volume": "-1%", "style": None},
}


AZURE_TW_PRESETS: dict[str, VoiceProfile] = {
    # Authentic Taiwan Mandarin Dragon LLM voice (calm conversational 0.98 pace, 100% pure TW accent)
    "hsiaochen_dragon": VoiceProfile(
        voice_id="zh-TW-HsiaoChen:DragonLatestNeural",
        lang="zh-TW",
        provider="azure",
        default_rate=0.98,
        convert_t2s=False,
        supports_styles=False,
        wrap_lang_tag=False,
        ssml_lang="zh-TW",
    ),
    # Warm multilingual DragonHD voice speaking zh-TW
    "ava_dragon": VoiceProfile(
        voice_id="en-US-Ava:DragonHDLatestNeural",
        lang="zh-TW",
        provider="azure",
        default_rate=0.98,
        convert_t2s=False,
        supports_styles=False,
        wrap_lang_tag=True,
        ssml_lang="zh-TW",
    ),
    # Expressive Mandarin DragonHDFlash with full <mstts:express-as> styles (mild zh-CN accent)
    "xiaoxiao2_dragon": VoiceProfile(
        voice_id="zh-CN-Xiaoxiao2:DragonHDFlashLatestNeural",
        lang="zh-TW",
        provider="azure",
        default_rate=0.98,
        convert_t2s=True,
        supports_styles=True,
        wrap_lang_tag=False,
        ssml_lang="zh-CN",
    ),
}

AZURE_DE_PRESETS: dict[str, VoiceProfile] = {
    # Audited Easy-German-grade natural young German host calibrated to A2->B1 learner pace (0.79 = -21%)
    "florian_dragon": VoiceProfile(
        voice_id="de-DE-Florian:DragonHDLatestNeural",
        lang="de-DE",
        provider="azure",
        default_rate=0.79,
        supports_styles=False,
        ssml_lang="de-DE",
    ),
    # High-drama MAI-Voice-2.1 with explicit emotion styles
    "klaus_mai": VoiceProfile(
        voice_id="de-DE-Klaus:MAI-Voice-2.1",
        lang="de-DE",
        provider="azure",
        default_rate=0.82,
        supports_styles=True,
        ssml_lang="de-DE",
    ),
}

EDGE_TW_PRESETS: dict[str, VoiceProfile] = {
    "ava": VoiceProfile(
        voice_id="en-US-AvaMultilingualNeural", lang="zh-TW", provider="edge", default_rate=1.02, convert_t2s=False
    ),
    "xiaoxiao": VoiceProfile(
        voice_id="zh-CN-XiaoxiaoNeural", lang="zh-TW", provider="edge", default_rate=1.02, convert_t2s=True
    ),
    "hsiaochen": VoiceProfile(
        voice_id="zh-TW-HsiaoChenNeural", lang="zh-TW", provider="edge", default_rate=1.02, convert_t2s=False
    ),
}

EDGE_DE_PRESETS: dict[str, VoiceProfile] = {
    "jonas": VoiceProfile(voice_id="de-AT-JonasNeural", lang="de-DE", provider="edge", default_rate=1.0),
    "christoph": VoiceProfile(voice_id="de-DE-ChristophNeural", lang="de-DE", provider="edge", default_rate=1.0),
}


def build_voice_map(
    provider: str = "azure",
    tw_preset: str | None = None,
    de_preset: str | None = None,
) -> dict[str, VoiceProfile]:
    if provider == "azure":
        tw_key = tw_preset or "hsiaochen_dragon"
        de_key = de_preset or "florian_dragon"
        return {
            "host_tw": AZURE_TW_PRESETS.get(tw_key, AZURE_TW_PRESETS["hsiaochen_dragon"]),
            "host_de": AZURE_DE_PRESETS.get(de_key, AZURE_DE_PRESETS["florian_dragon"]),
        }
    tw_key = tw_preset or "ava"
    de_key = de_preset or "jonas"
    return {
        "host_tw": EDGE_TW_PRESETS.get(tw_key, EDGE_TW_PRESETS["ava"]),
        "host_de": EDGE_DE_PRESETS.get(de_key, EDGE_DE_PRESETS["jonas"]),
    }


DEFAULT_VOICE_MAP: dict[str, VoiceProfile] = build_voice_map("azure")


def _rate_to_pct_str(rate: float) -> str:
    pct = int(round((rate - 1.0) * 100))
    return f"{pct:+d}%"


def _build_azure_ssml(
    spoken_text: str,
    profile: VoiceProfile,
    rate_str: str,
    azure_pitch: str,
    volume: str,
    style: str | None = None,
    style_degree: float | None = None,
    intonation: list[dict[str, str]] | None = None,
) -> str:
    """
    Constructs valid W3C SSML for Azure Speech Service:
    - Safely XML-escapes spoken text
    - Injects <prosody contour="..."> on matched target spans (e.g. rising question "okay?")
    - Never applies pitch shifts to tonal zh-TW/zh-CN speech
    - Uses <mstts:express-as> only when profile.supports_styles is True
    """
    inner = xml_escape(spoken_text)

    # Apply explicit per-span intonation contours (e.g. rising question mark on "okay?")
    if intonation:
        for rule in intonation:
            match_txt = xml_escape(rule.get("match", ""))
            contour = rule.get("contour", "").strip()
            span_rate = rule.get("rate", "").strip()
            if match_txt and match_txt in inner and (contour or span_rate):
                attrs = []
                if contour:
                    attrs.append(f'contour="{xml_escape(contour)}"')
                if span_rate:
                    attrs.append(f'rate="{xml_escape(span_rate)}"')
                tagged = f"<prosody {' '.join(attrs)}>{match_txt}</prosody>"
                inner = inner.replace(match_txt, tagged, 1)

    # Wrap with outer prosody if non-default
    prosody_attrs = []
    if rate_str != "+0%":
        prosody_attrs.append(f'rate="{rate_str}"')
    if profile.lang == "de-DE" and azure_pitch and azure_pitch != "+0%":
        prosody_attrs.append(f'pitch="{azure_pitch}"')
    if volume and volume != "+0%":
        prosody_attrs.append(f'volume="{volume}"')

    if prosody_attrs:
        inner = f"<prosody {' '.join(prosody_attrs)}>{inner}</prosody>"

    # Optional <mstts:express-as> only for voices with StyleList
    ns_mstts = ""
    if profile.supports_styles and style:
        ns_mstts = ' xmlns:mstts="https://www.w3.org/2001/mstts"'
        deg_attr = f' styledegree="{style_degree:.2f}"' if style_degree else ""
        inner = f'<mstts:express-as style="{xml_escape(style)}"{deg_attr}>{inner}</mstts:express-as>'

    if profile.wrap_lang_tag:
        inner = f'<lang xml:lang="{profile.lang}">{inner}</lang>'

    speak_lang = profile.ssml_lang or profile.lang
    return (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis"{ns_mstts} xml:lang="{speak_lang}">'
        f'<voice name="{xml_escape(profile.voice_id)}">{inner}</voice>'
        f"</speak>"
    )


def _cache_key(provider: str, voice_id: str, payload_text: str, rate_str: str, pitch: str, volume: str) -> str:
    payload = json.dumps(
        {
            "v": 4,
            "provider": provider,
            "voice": voice_id,
            "payload": payload_text,
            "rate": rate_str,
            "pitch": pitch,
            "volume": volume,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _azure_post_sync(ssml: str, region: str, api_key: str, output_format: str) -> bytes:
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    req = urllib.request.Request(
        url,
        data=ssml.encode("utf-8"),
        headers={
            "Ocp-Apim-Subscription-Key": api_key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": output_format,
            "User-Agent": "DePodcastStudio/2.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        return resp.read()


async def _synthesize_azure_one(
    ssml: str,
    region: str,
    api_key: str,
    out_path: Path,
    output_format: str = "audio-48khz-192kbitrate-mono-mp3",
    retries: int = 6,
) -> Path:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            data = await asyncio.to_thread(_azure_post_sync, ssml, region, api_key, output_format)
            if len(data) < 256:
                raise RuntimeError("Azure synthesized audio unexpectedly small")
            tmp_path = out_path.with_suffix(".tmp.mp3")
            tmp_path.write_bytes(data)
            tmp_path.replace(out_path)
            return out_path
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 429:
                # Azure Free F0 rate limit: respect Retry-After or back off politely
                retry_after = exc.headers.get("Retry-After")
                wait_s = float(retry_after) if (retry_after and retry_after.isdigit()) else min(20.0, 3.0 * attempt)
                await asyncio.sleep(wait_s)
            elif exc.code >= 500:
                await asyncio.sleep(1.5 * attempt)
            else:
                body = exc.read().decode("utf-8", errors="replace")[:250]
                raise RuntimeError(f"Azure Speech HTTP {exc.code} (non-retryable): {body}") from exc
        except Exception as exc:
            last_err = exc
            await asyncio.sleep(1.5 * attempt)
    raise RuntimeError(f"Azure Speech failed after {retries} attempts: {last_err}") from last_err


async def _synthesize_edge_one(
    text: str,
    voice_id: str,
    rate_str: str,
    pitch: str,
    volume: str,
    out_path: Path,
    retries: int = 4,
) -> Path:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            comm = edge_tts.Communicate(
                text=text, voice=voice_id, rate=rate_str, pitch=pitch, volume=volume
            )
            tmp_path = out_path.with_suffix(".tmp.mp3")
            await comm.save(str(tmp_path))
            if tmp_path.stat().st_size < 256:
                raise RuntimeError("Synthesized audio unexpectedly small")
            tmp_path.replace(out_path)
            return out_path
        except Exception as exc:
            last_err = exc
            await asyncio.sleep(0.8 * attempt)
    raise RuntimeError(f"Edge TTS failed after {retries} attempts ({voice_id}): {last_err}") from last_err


async def synthesize_script_segments(
    script_data: dict[str, Any],
    lexicon: dict[str, Any],
    cache_dir: Path,
    voice_map: dict[str, VoiceProfile] | None = None,
    region: str = "eastus",
    concurrency: int | None = None,
) -> list[dict[str, Any]]:
    """
    Synthesizes every segment using strictly isolated monolingual voices + tonal-safe Chinese prosody.
    Supports both Azure Speech Service (48kHz SSML) and Edge TTS fallback.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    vmap = voice_map or DEFAULT_VOICE_MAP
    uses_azure = any(p.provider == "azure" for p in vmap.values())

    api_key = ""
    if uses_azure:
        api_key = (os.environ.get("AZURE_SPEECH_RAW_KEY") or os.environ.get("AZURE_SPEECH_KEY") or "").strip()
        if not api_key:
            raise RuntimeError("Azure Speech provider selected, but AZURE_SPEECH_RAW_KEY is not set.")

    # Gentle concurrency for Azure Free F0 rate limits
    eff_conc = concurrency or (2 if uses_azure else 3)
    sem = asyncio.Semaphore(eff_conc)
    segments = script_data["segments"]

    async def process(seg: dict[str, Any]) -> dict[str, Any]:
        speaker = seg["speaker"]
        lang = seg["lang"]
        profile = vmap[speaker]
        if profile.lang != lang:
            raise ValueError(f"Segment {seg['id']} lang={lang} does not match speaker profile lang={profile.lang}")

        zh_reading = ""
        pron_fixes: list[dict[str, str]] = []
        if lang == "zh-TW":
            zh_res = resolve_zh_pronunciation(seg, lexicon)
            spoken_text = zh_res.spoken_text
            zh_reading = zh_res.annotated_zhuyin
            pron_fixes = [
                {
                    "source": fx.source,
                    "from": fx.src,
                    "to": fx.dst,
                    "from_zhuyin": fx.src_zhuyin,
                    "to_zhuyin": fx.dst_zhuyin,
                }
                for fx in zh_res.applied_fixes
            ]
        else:
            raw_text = seg.get("tts_text") or seg["text"]
            spoken_text = normalize_for_tts(raw_text, lang, lexicon)

        if profile.convert_t2s and _T2S is not None:
            spoken_text = _T2S.convert(spoken_text)

        mood_name = seg.get("mood", "chat")
        mood = MOOD_PRESETS.get(mood_name, MOOD_PRESETS["neutral"])
        base_rate = float(seg.get("rate", profile.default_rate))

        if lang == "zh-TW":
            # CRITICAL: NEVER pitch-shift tonal Mandarin! Use gentle rate & volume modulation only.
            gentle_delta = max(-0.02, min(0.02, mood["rate_delta"] * 0.6))
            eff_rate = max(0.93, min(1.02, base_rate + gentle_delta))
            edge_pitch = "+0Hz"
            azure_pitch = "+0%"
            volume = seg.get("volume") or mood["volume"]
        else:
            # Respect explicit learner slow/medium rates cleanly without speeding up
            if "rate" in seg:
                eff_rate = max(0.70, min(0.95, base_rate))
            else:
                eff_rate = max(0.72, min(0.90, base_rate + mood["rate_delta"]))
            edge_pitch = seg.get("pitch") or mood["pitch"]
            azure_pitch = seg.get("azure_pitch") or mood["azure_pitch"]
            volume = seg.get("volume") or mood["volume"]

        rate_str = _rate_to_pct_str(eff_rate)
        intonation = seg.get("intonation")

        vocab_drill_meta: dict[str, Any] | None = None
        if lang == "de-DE" and seg.get("vocab_drill"):
            drill_spec, drill_errs = parse_vocab_drill(seg, lexicon)
            if drill_errs or drill_spec is None:
                raise ValueError(f"Invalid vocab_drill on segment {seg['id']}: {drill_errs}")
            out_path, _, vocab_drill_meta = await synthesize_vocab_drill_segment(
                spec=drill_spec,
                profile=profile,
                lexicon=lexicon,
                cache_dir=cache_dir,
                rate_str=rate_str,
                azure_pitch=azure_pitch,
                edge_pitch=edge_pitch,
                volume=volume,
                region=region,
                api_key=api_key,
                sem=sem,
                build_azure_ssml_fn=_build_azure_ssml,
                synth_azure_fn=_synthesize_azure_one,
                synth_edge_fn=_synthesize_edge_one,
                normalize_fn=normalize_for_tts,
            )
        elif profile.provider == "azure":
            style = seg.get("style") or mood.get("style")
            style_deg = seg.get("style_degree")
            ssml = _build_azure_ssml(
                spoken_text=spoken_text,
                profile=profile,
                rate_str=rate_str,
                azure_pitch=azure_pitch,
                volume=volume,
                style=style,
                style_degree=style_deg,
                intonation=intonation,
            )
            key = _cache_key("azure", profile.voice_id, ssml, rate_str, azure_pitch, volume)
            out_path = cache_dir / f"{key}.mp3"
            if not out_path.exists():
                async with sem:
                    await _synthesize_azure_one(ssml, region=region, api_key=api_key, out_path=out_path)
                    await asyncio.sleep(0.45)
        else:
            key = _cache_key("edge", profile.voice_id, spoken_text, rate_str, edge_pitch, volume)
            out_path = cache_dir / f"{key}.mp3"
            if not out_path.exists():
                async with sem:
                    await _synthesize_edge_one(spoken_text, profile.voice_id, rate_str, edge_pitch, volume, out_path)
                    await asyncio.sleep(0.14)

        enriched = dict(seg)
        enriched["spoken_text"] = spoken_text
        if zh_reading:
            enriched["zh_reading"] = zh_reading
        if pron_fixes:
            enriched["pronunciation_fixes"] = pron_fixes
        if vocab_drill_meta:
            enriched["vocab_drill_meta"] = vocab_drill_meta
        enriched["provider"] = profile.provider
        enriched["voice_id"] = profile.voice_id
        enriched["applied_mood"] = mood_name
        enriched["applied_rate"] = rate_str
        enriched["applied_pitch"] = azure_pitch if profile.provider == "azure" else edge_pitch
        enriched["audio_path"] = str(out_path)
        return enriched

    return await asyncio.gather(*[process(seg) for seg in segments])
