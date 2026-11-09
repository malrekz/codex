#!/usr/bin/env python3
"""Keep release cache defaults scoped to the invoking user's cache namespace."""
from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXPECTED = "/pool/cache/mcramer/codex"
FORBIDDEN = "/pool/cache" + "/codex"


class CacheDefaultTests(unittest.TestCase):
    def test_all_release_defaults_use_the_mcramer_namespace(self) -> None:
        paths = (
            ROOT / "Makefile",
            ROOT / "scripts/release/build-codex.sh",
            ROOT / "scripts/release/common.sh",
            ROOT / "scripts/release/linux_linker.py",
            ROOT / ".mcr/COMPILING.md",
        )
        for path in paths:
            content = path.read_text(encoding="utf-8")
            with self.subTest(path=path):
                self.assertIn(EXPECTED, content)
                self.assertNotIn(FORBIDDEN, content)

        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        build_script = (ROOT / "scripts/release/build-codex.sh").read_text(encoding="utf-8")
        linker = (ROOT / "scripts/release/linux_linker.py").read_text(encoding="utf-8")
        common = (ROOT / "scripts/release/common.sh").read_text(encoding="utf-8")
        self.assertIn("RELEASE_CACHE_ROOT ?= /pool/cache/mcramer/codex", makefile)
        self.assertIn('DEFAULT_CACHE_ROOT="/pool/cache/mcramer/codex"', build_script)
        self.assertIn('RELEASE_CACHE_ROOT", "/pool/cache/mcramer/codex"', linker)
        self.assertIn('RELEASE_CACHE_ROOT:-/pool/cache/mcramer/codex', common)


if __name__ == "__main__":
    unittest.main()
