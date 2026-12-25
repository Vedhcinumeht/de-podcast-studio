#!/usr/bin/env python3
"""Automated regression tests for DE Podcast Studio v2.0 framework invariants."""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from de_spelling import build_azure_spelling_ssml, parse_vocab_drill, tokenize_german_spelling
from linter import lint_script, load_blueprint, load_lexicon
from zh_pronunciation import resolve_zh_pronunciation

ROOT = Path(__file__).parent.parent


class FrameworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lexicon = load_lexicon(ROOT / "config" / "lexicon.yaml")
        cls.blueprint = load_blueprint(ROOT / "config" / "episode_blueprint.yaml")
        cls.ep1 = json.loads((ROOT / "episodes/ep001_munich_christmas/script.json").read_text(encoding="utf-8"))
        cls.ep2 = json.loads((ROOT / "episodes/ep002_airport_silvester_dogs/script.json").read_text(encoding="utf-8"))

    def test_zh_colloquial_gougou_and_polyphone(self) -> None:
        seg = {"id": "t1", "lang": "zh-TW", "speaker": "host_tw", "text": "帶狗狗去還杯子吧！"}
        res = resolve_zh_pronunciation(seg, self.lexicon)
        self.assertEqual(res.original_text, "帶狗狗去還杯子吧！")
        self.assertEqual(res.spoken_text, "帶狗勾去環杯子吧！")
        self.assertEqual(len(res.applied_fixes), 2)
        self.assertEqual(res.alerts, [])

    def test_zh_unreviewed_third_tone_reduplication_alerts(self) -> None:
        seg = {"id": "t2", "lang": "zh-TW", "speaker": "host_tw", "text": "這隻小小鳥鳥飛起來了"}
        res = resolve_zh_pronunciation(seg, self.lexicon)
        self.assertTrue(any("鳥鳥" in a for a in res.alerts))

    def test_zh_segment_level_override(self) -> None:
        seg = {
            "id": "t3",
            "lang": "zh-TW",
            "speaker": "host_tw",
            "text": "這隻鳥鳥超可愛",
            "zh_pronunciation": {"reviewed": True, "overrides": {"鳥鳥": "鳥ㄋㄧㄠ"}},
        }
        res = resolve_zh_pronunciation(seg, self.lexicon)
        self.assertIn("鳥ㄋㄧㄠ", res.spoken_text)
        self.assertEqual(res.alerts, [])

    def test_german_spelling_umlaut_and_scharfes_s(self) -> None:
        for word, expected_special in [
            ("Märkte", "A Umlaut"),
            ("Böller", "O Umlaut"),
            ("Glühwein", "U Umlaut"),
            ("Straße", "scharfes S"),
        ]:
            tokens, _, specials = tokenize_german_spelling(word, self.lexicon)
            spoken = [t["spoken"] for t in tokens if t["kind"] != "space"]
            self.assertIn(expected_special, spoken)
            self.assertTrue(any(s["spoken"] == expected_special for s in specials))
            # Never pass bare ä/ö/ü/ß into SSML spelling body
            spec, errs = parse_vocab_drill({"text": word, "vocab_drill": {"phrase": word, "spell": word}}, self.lexicon)
            self.assertEqual(errs, [])
            ssml = build_azure_spelling_ssml(spec, self.lexicon)
            self.assertIn(expected_special, ssml)
            for bare in ("ä", "ö", "ü", "ß", "Ä", "Ö", "Ü"):
                self.assertNotIn(bare, ssml)

    def test_german_spelling_rejects_gap_under_300ms(self) -> None:
        seg = {
            "id": "d1",
            "lang": "de-DE",
            "speaker": "host_de",
            "text": "der Markt.",
            "vocab_drill": {"phrase": "der Markt", "spell": "Markt", "letter_gap_ms": 200},
        }
        _, errs = parse_vocab_drill(seg, self.lexicon)
        self.assertTrue(any("300ms" in e for e in errs))

    def test_blueprint_section_order_violation_fails_lint(self) -> None:
        bad = copy.deepcopy(self.ep2)
        # Swap intro and story_slow order -> must FAIL lint
        bad["segments"][0]["section"] = "story_slow"
        bad["segments"][0]["speaker"] = "host_de"
        bad["segments"][0]["lang"] = "de-DE"
        bad["segments"][0]["text"] = "Hallo!"
        rep = lint_script(bad, self.lexicon, self.blueprint)
        self.assertFalse(rep.ok)
        self.assertTrue(any(i.code == "SECTION_ORDER_VIOLATION" for i in rep.issues))

    def test_ep01_and_ep02_pass_strict_lint_zero_issues(self) -> None:
        rep1 = lint_script(self.ep1, self.lexicon, self.blueprint)
        rep2 = lint_script(self.ep2, self.lexicon, self.blueprint)
        self.assertTrue(rep1.ok)
        self.assertEqual(rep1.issues, [])
        self.assertTrue(rep2.ok)
        self.assertEqual(rep2.issues, [])

    def test_30_letter_german_alphabet_bank_audited_and_stitches(self) -> None:
        import tempfile
        from de_spelling import measure_spelling_gaps, stitch_spelling_from_bank, verify_alphabet_bank

        bank = verify_alphabet_bank()
        self.assertTrue(bank["ok"], f"Alphabet bank failed audit: {bank}")
        self.assertEqual(bank["present_count"], 30)
        self.assertEqual(bank["missing_files"], [])
        self.assertEqual(bank["unaudited_chars"], [])

        with tempfile.TemporaryDirectory() as td:
            for word in ("Böller", "Straße", "Tassenpfand"):
                spec, errs = parse_vocab_drill(
                    {"text": word, "vocab_drill": {"phrase": word, "spell": word, "letter_gap_ms": 350}},
                    self.lexicon,
                )
                self.assertEqual(errs, [])
                out_mp3 = Path(td) / f"{word}.mp3"
                stitch_spelling_from_bank(spec, self.lexicon, out_mp3)
                gaps = measure_spelling_gaps(out_mp3, spec.letter_count)
                self.assertTrue(gaps["meets_300ms_floor"], f"{word} gap audit failed: {gaps}")
                self.assertGreaterEqual(gaps["min_gap_ms"], 300)

    def test_transcript_vtt_srt_json_and_chapters(self) -> None:
        from build_transcripts import (
            generate_chapters_json,
            generate_podcastindex_json,
            generate_srt,
            generate_vtt,
        )

        mpath = ROOT / "episodes/ep002_airport_silvester_dogs/build/ep002_airport_silvester_dogs_manifest.json"
        manifest = json.loads(mpath.read_text(encoding="utf-8"))

        vtt = generate_vtt(manifest)
        self.assertTrue(vtt.startswith("WEBVTT\n"))
        self.assertIn("<v 小安>", vtt)
        self.assertIn("<v Lukas>Hallo zusammen! Ich bin Lukas. （大家好！我是 Lukas。）</v>", vtt)
        self.assertIn("［拼讀：B · Ö (O-Umlaut) · L · L · E · R］</v>", vtt)

        srt = generate_srt(manifest)
        self.assertIn("1\n00:00:", srt)
        self.assertIn("Lukas：der Böller, die Böller. （鞭炮、爆竹（單數 / 複數））", srt)

        js = generate_podcastindex_json(manifest)
        self.assertEqual(js["version"], "1.0.0")
        self.assertEqual(len(js["segments"]), len(manifest["segments"]))

        ch = generate_chapters_json(manifest)
        self.assertEqual(ch["version"], "1.2.0")
        self.assertEqual(len(ch["chapters"]), 5)


if __name__ == "__main__":
    unittest.main()
