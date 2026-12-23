#!/usr/bin/env python3
"""
Reusable Pipeline CLI for Taiwanese A2->B1 German Learning Podcast Studio.
Usage:
    python pipeline.py episodes/ep001_munich_christmas/script.json
    python pipeline.py episodes/ep001_munich_christmas/script.json --provider azure --region eastus --strict-review
    python pipeline.py episodes/ep001_munich_christmas/script.json --provider edge --tw-voice ava
Runs:
    1. Canonical Blueprint, Language-Purity, Pronunciation & Spelling Linter (linter.py)
    2. Chinese Pronunciation Annotation & Correction Report (zh_pronunciation.py)
    3. Monolingual-Locked Cached TTS Synthesis + Slow German Vocab Spelling Drills (tts_engine.py + de_spelling.py)
    4. Broadcast Mastering (-16 LUFS) + Per-Section Slices (build/sections/) + Per-Segment Clips (build/segments/)
    5. Per-Section Automated Review Loop Gate (review_loop.py)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from audio_master import master_episode
from linter import lint_script, load_blueprint, load_lexicon
from review_loop import review_episode
from tts_engine import build_voice_map, synthesize_script_segments
from zh_pronunciation import generate_zh_pronunciation_report


ROOT = Path(__file__).parent


def run_pipeline(
    script_path: Path,
    bitrate: str = "96k",
    provider: str | None = None,
    region: str = "eastus",
    tw_voice: str | None = None,
    de_voice: str | None = None,
    strict_review: bool = False,
) -> dict:
    lexicon = load_lexicon(ROOT / "config" / "lexicon.yaml")
    blueprint = load_blueprint(ROOT / "config" / "episode_blueprint.yaml")
    script_data = json.loads(script_path.read_text(encoding="utf-8"))

    # Auto-select Azure when AZURE_SPEECH_RAW_KEY is present unless explicitly overridden
    if provider is None:
        provider = "azure" if os.environ.get("AZURE_SPEECH_RAW_KEY") else "edge"

    ep_id = script_data.get("episode_id", script_path.stem)
    out_dir = script_path.parent / "build"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Step 1: Lint strictly against canonical blueprint, language purity, pronunciation & spelling rules
    report = lint_script(script_data, lexicon, blueprint)
    report.print_summary()
    if not report.ok:
        raise SystemExit("Pipeline halted: script failed canonical blueprint / language-purity / spelling lint!")

    # Step 2: Generate complete Chinese pronunciation annotation & correction report
    zh_report_path = out_dir / f"{ep_id}_zh_pronunciation_report.md"
    _, zh_results = generate_zh_pronunciation_report(script_data, lexicon, out_path=zh_report_path)
    zh_fixes = [(r.segment_id, fx) for r in zh_results for fx in r.applied_fixes]
    print(f"\n=== zh-TW Pronunciation Ledger ({len(zh_results)} segments, {len(zh_fixes)} fixes) ===")
    for sid, fx in zh_fixes:
        print(f"  [FIX] ({sid}) {fx.src} ({fx.src_zhuyin}) -> {fx.dst} ({fx.dst_zhuyin}) [{fx.source}]")
    print(f"  Full Zhuyin report saved: {zh_report_path}")

    # Step 3: Synthesize monolingually with cache (including slow German spelling drills)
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

    # Step 4: Broadcast mastering + per-section & per-segment slice exports
    print(f"Mastering episode & exporting section/segment slices to {out_dir}...")
    manifest = master_episode(
        script_data=script_data,
        synthesized_segments=synth_segs,
        output_dir=out_dir,
        assets_dir=ROOT / "assets",
        bitrate=bitrate,
    )
    manifest["tts_provider"] = provider
    manifest["voices"] = {
        "host_tw": vmap["host_tw"].voice_id,
        "host_de": vmap["host_de"].voice_id,
    }
    manifest["zh_pronunciation_report"] = zh_report_path.name
    manifest["review_report"] = f"{ep_id}_review_report.md"
    manifest_path = out_dir / f"{ep_id}_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # Step 5: Per-section automated review loop gate
    review_report = review_episode(manifest_path, script_path=script_path, strict=strict_review)
    manifest["review_status"] = review_report["overall_status"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    dur_s = manifest["duration_ms"] / 1000.0
    print(f"\nDONE! Episode '{manifest['title']}' built successfully.")
    print(f"  Provider:       {provider} | TW={vmap['host_tw'].voice_id} | DE={vmap['host_de'].voice_id}")
    print(f"  MP3:            {out_dir / manifest['mp3_path']} ({dur_s:.1f}s)")
    print(f"  Section Slices: {out_dir / 'sections'} ({len(manifest.get('section_slices', []))} files)")
    print(f"  Segment Clips:  {out_dir / 'segments'} ({len(manifest.get('segments', []))} files)")
    print(f"  ZH Ledger:      {zh_report_path}")
    print(f"  Review Gate:    {review_report['overall_status']} ({out_dir / manifest['review_report']})")
    if manifest.get("loudnorm_metrics"):
        lm = manifest["loudnorm_metrics"]
        print(f"  Loudness:       {lm.get('output_i', '?')} LUFS | True Peak: {lm.get('output_tp', '?')} dBTP")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Taiwanese A2->B1 German Podcast Pipeline")
    parser.add_argument("script", type=Path, help="Path to episode script.json")
    parser.add_argument("--provider", choices=["azure", "edge"], default=None, help="TTS provider (default: auto)")
    parser.add_argument("--region", default="eastus", help="Azure Speech region (default: eastus)")
    parser.add_argument("--bitrate", default="96k", help="Output MP3 bitrate (default: 96k)")
    parser.add_argument("--tw-voice", default=None, help="Chinese host voice preset")
    parser.add_argument("--de-voice", default=None, help="German partner voice preset")
    parser.add_argument("--strict-review", action="store_true", help="Exit non-zero if any per-section review gate fails")
    args = parser.parse_args()

    run_pipeline(
        script_path=args.script.resolve(),
        bitrate=args.bitrate,
        provider=args.provider,
        region=args.region,
        tw_voice=args.tw_voice,
        de_voice=args.de_voice,
        strict_review=args.strict_review,
    )


if __name__ == "__main__":
    main()
