#!/usr/bin/env python3
"""
Reusable Pipeline CLI for Taiwanese A2->B1 German Learning Podcast Studio.
Usage:
    python pipeline.py episodes/ep001_munich_christmas/script.json
    python pipeline.py episodes/ep001_munich_christmas/script.json --provider azure --region eastus
    python pipeline.py episodes/ep001_munich_christmas/script.json --provider edge --tw-voice ava
Runs:
    1. Strict Script & Language-Purity Linter (blocks mixed-language / Mainland terms)
    2. Monolingual-Locked Cached TTS Synthesis (Azure Speech 48kHz SSML or Edge TTS fallback)
    3. Broadcast Mastering (-16 LUFS, acoustic cues, ID3 chapters, Anki deck, synced manifest)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from audio_master import master_episode
from linter import lint_script, load_lexicon
from tts_engine import build_voice_map, synthesize_script_segments


ROOT = Path(__file__).parent


def run_pipeline(
    script_path: Path,
    bitrate: str = "96k",
    provider: str | None = None,
    region: str = "eastus",
    tw_voice: str | None = None,
    de_voice: str | None = None,
) -> dict:
    lexicon = load_lexicon(ROOT / "config" / "lexicon.yaml")
    script_data = json.loads(script_path.read_text(encoding="utf-8"))

    # Auto-select Azure when AZURE_SPEECH_RAW_KEY is present unless explicitly overridden
    if provider is None:
        provider = "azure" if os.environ.get("AZURE_SPEECH_RAW_KEY") else "edge"

    # Step 1: Lint strictly
    report = lint_script(script_data, lexicon)
    report.print_summary()
    if not report.ok:
        raise SystemExit("Pipeline halted: script failed language-purity / localization lint!")

    # Step 2: Synthesize monolingually with cache
    ep_id = script_data.get("episode_id", script_path.stem)
    cache_dir = ROOT / ".cache" / "tts" / ep_id
    vmap = build_voice_map(provider=provider, tw_preset=tw_voice, de_preset=de_voice)
    print(
        f"\nSynthesizing {len(script_data['segments'])} segments via [{provider}] "
        f"(tw={vmap['host_tw'].voice_id}, de={vmap['host_de'].voice_id})..."
    )
    synth_segs = asyncio.run(
        synthesize_script_segments(script_data, lexicon, cache_dir, voice_map=vmap, region=region)
    )
    print("TTS synthesis complete.")

    # Step 3: Broadcast mastering & packaging
    out_dir = script_path.parent / "build"
    print(f"Mastering episode to {out_dir}...")
    manifest = master_episode(
        script_data=script_data,
        synthesized_segments=synth_segs,
        output_dir=out_dir,
        assets_dir=ROOT / "assets",
        bitrate=bitrate,
    )
    # Record provider & voice metadata into manifest for transparency
    manifest["tts_provider"] = provider
    manifest["voices"] = {
        "host_tw": vmap["host_tw"].voice_id,
        "host_de": vmap["host_de"].voice_id,
    }
    manifest_path = out_dir / f"{ep_id}_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    dur_s = manifest["duration_ms"] / 1000.0
    print(f"\nDONE! Episode '{manifest['title']}' built successfully.")
    print(f"  Provider: {provider} | TW={vmap['host_tw'].voice_id} | DE={vmap['host_de'].voice_id}")
    print(f"  MP3:      {manifest['mp3_path']} ({dur_s:.1f}s)")
    print(f"  Anki TSV: {manifest['anki_tsv_path']}")
    if manifest.get("loudnorm_metrics"):
        lm = manifest["loudnorm_metrics"]
        print(f"  Loudness: {lm.get('output_i', '?')} LUFS | True Peak: {lm.get('output_tp', '?')} dBTP")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Taiwanese A2->B1 German Podcast Pipeline")
    parser.add_argument("script", type=Path, help="Path to episode script.json")
    parser.add_argument("--provider", choices=["azure", "edge"], default=None, help="TTS provider (default: auto)")
    parser.add_argument("--region", default="eastus", help="Azure Speech region (default: eastus)")
    parser.add_argument("--bitrate", default="96k", help="Output MP3 bitrate (default: 96k)")
    parser.add_argument("--tw-voice", default=None, help="Chinese host voice preset")
    parser.add_argument("--de-voice", default=None, help="German partner voice preset")
    args = parser.parse_args()

    run_pipeline(
        script_path=args.script.resolve(),
        bitrate=args.bitrate,
        provider=args.provider,
        region=args.region,
        tw_voice=args.tw_voice,
        de_voice=args.de_voice,
    )


if __name__ == "__main__":
    main()
