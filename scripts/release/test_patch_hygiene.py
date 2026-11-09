#!/usr/bin/env python3
"""Regression tests for serialized patch target operations."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_contract import verify_patch_target_hygiene


class PatchHygieneTests(unittest.TestCase):
    def write_series(self, directory: Path, names: list[str]) -> None:
        (directory / "series").write_text("\n".join(names) + "\n", encoding="utf-8")

    def test_duplicate_target_in_one_patch_fails(self) -> None:
        with tempfile.TemporaryDirectory(prefix="patch-hygiene-") as raw:
            directory = Path(raw)
            patch = directory / "one.patch"
            patch.write_text(
                "diff --git a/file b/file\n--- a/file\n+++ b/file\n"
                "@@ -1 +1 @@\n-a\n+b\n"
                "diff --git a/file b/file\n--- a/file\n+++ b/file\n"
                "@@ -1 +1 @@\n-a\n+c\n",
                encoding="utf-8",
            )
            self.write_series(directory, [patch.name])
            with self.assertRaisesRegex(ValueError, "duplicate target operation"):
                verify_patch_target_hygiene(directory, directory / "series")

    def test_memories_v2_summary_cannot_be_owned_by_two_patches(self) -> None:
        with tempfile.TemporaryDirectory(prefix="patch-hygiene-") as raw:
            directory = Path(raw)
            for name, value in (("one.patch", "a"), ("two.patch", "b")):
                (directory / name).write_text(
                    f"diff --git a/codex-rs/memories_v2/memory_summary.md b/codex-rs/memories_v2/memory_summary.md\n"
                    "--- a/codex-rs/memories_v2/memory_summary.md\n"
                    "+++ b/codex-rs/memories_v2/memory_summary.md\n"
                    f"@@ -1 +1 @@\n-a\n+{value}\n",
                    encoding="utf-8",
                )
            self.write_series(directory, ["one.patch", "two.patch"])
            with self.assertRaisesRegex(ValueError, "conflicting duplicate operation"):
                verify_patch_target_hygiene(directory, directory / "series")


if __name__ == "__main__":
    unittest.main()
