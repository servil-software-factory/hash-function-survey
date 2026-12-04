#!/usr/bin/env python3
"""Unit tests for tools/validate.py and tools/build.py."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))

import build as builder
import validate as validator


class SurveyTests(unittest.TestCase):
    def test_validate_repo_data_passes(self) -> None:
        errors = validator.validate()
        self.assertEqual(errors, [])

    def test_validate_catches_broken_ref_and_status_mismatch(self) -> None:
        data = json.loads(validator.DATA_PATH.read_text(encoding="utf-8"))
        essay = validator.ESSAY_PATH.read_text(encoding="utf-8")
        data["hashes"][0]["collision"]["refs"] = ["9999"]
        cur_safe = data["hashes"][0]["preimage"]["safe"]
        data["hashes"][0]["preimage"]["safe"] = "g" if cur_safe != "g" else "r"
        with tempfile.TemporaryDirectory() as td:
            dp = Path(td) / "survey.json"
            ep = Path(td) / "essay.md"
            dp.write_text(json.dumps(data), encoding="utf-8")
            ep.write_text(essay, encoding="utf-8")
            errs = validator.validate(dp, ep)
        self.assertTrue(any("unknown reference '9999'" in e for e in errs), errs)
        self.assertTrue(any("final event status" in e for e in errs), errs)

    def test_resolve_timeline_transitions(self) -> None:
        events = [
            {"year": 1995, "status": "g", "refs": ["29"]},
            {"year": 2005, "status": "r", "refs": ["15"]},
            {"year": 2017, "status": "r", "refs": ["53"]},
        ]
        tl = builder.resolve_timeline(events, 1989, 2017)
        self.assertNotIn(1994, tl)
        self.assertEqual(tl[1995]["status"], "g")
        self.assertEqual(tl[2004]["status"], "g")
        self.assertEqual(tl[2005]["status"], "r")
        self.assertEqual(tl[2017]["event"]["refs"], ["53"])

    def test_html_and_typst_generation_deterministic(self) -> None:
        data = json.loads(validator.DATA_PATH.read_text(encoding="utf-8"))
        blocks = builder.parse_essay_blocks(validator.ESSAY_PATH.read_text(encoding="utf-8"))
        html1 = builder.build_html(data, blocks)
        html2 = builder.build_html(data, blocks)
        typ1 = builder.build_typst(data, blocks)
        typ2 = builder.build_typst(data, blocks)
        self.assertEqual(html1, html2)
        self.assertEqual(typ1, typ2)
        self.assertIn("symmetric-cryptography-survey.pdf", html1)
        self.assertIn("Symmetric Cryptography Survey", html1)
        self.assertIn("Symmetric Cryptography Survey", typ1)
        self.assertIn("BOSL-1.0", html1)
        self.assertIn("Rabin (DES)", html1)
        self.assertIn("Merkle (CBC-DES)", html1)
        self.assertIn("Merkle (DM-DES)", html1)
        self.assertIn("Stacked Comparison", html1)
        self.assertIn("SHAttered", html1)
        self.assertIn("Figure 1", typ1)
        self.assertIn("Figure 2", typ1)
        self.assertIn("Figure 3", typ1)
        self.assertIn("AI agents working for Zooko Wilcox", html1)
        self.assertIn("AI agents working for Zooko Wilcox", typ1)
        self.assertNotIn("Hash collisions", html1)
        self.assertNotIn("Hash collisions", typ1)
        for name in ("DES", "3DES", "RC4", "A5/1", "GOST 28147-89", "CAST5 (CAST-128)", "AES (Rijndael)", "Salsa20", "ChaCha20", "BLAKE2", "BLAKE3"):
            self.assertIn(name, html1)
            self.assertIn(name, typ1)
        self.assertNotIn("RC5", html1)
        self.assertNotIn("RC5", typ1)
        self.assertIn("Salsa20 → ChaCha20 → Blake → BLAKE2 → BLAKE3", html1)
        self.assertIn("Salsa20 → ChaCha20 → Blake → BLAKE2 → BLAKE3", typ1)
        self.assertIn("'77", typ1)
        self.assertIn("'78", typ1)
        self.assertIn("'87", typ1)
        self.assertIn("cite-popover", html1)
        self.assertIn("openPopoverForEvent", html1)
        self.assertNotIn("markdeep.min.js", html1)


if __name__ == "__main__":
    unittest.main()
