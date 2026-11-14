#!/usr/bin/env python3
"""Tests for active-repository completed-output reset and schema publication."""
from __future__ import annotations

from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_completed_output as completed


class CompletedOutputTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="completed-output-")
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "mcr/main", str(self.repo)], check=True,
                       capture_output=True, timeout=30)
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", "-c", "core.hooksPath=/dev/null",
                        "commit", "--allow-empty", "-qm", "fixture"], check=True,
                       capture_output=True, timeout=30)
        self.completed = self.repo / ".mcr" / "COMPLETED"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_reset_force_wipes_entire_completed_tree(self) -> None:
        stale = self.completed / "config-instructions" / "stale.md"
        stale.parent.mkdir(parents=True)
        stale.write_bytes(b"stale")
        (self.completed / "config.schema.json").write_bytes(b"old schema")
        (self.completed / "unrelated-output.txt").write_bytes(b"old")

        completed.reset_completed(self.repo, self.completed)

        self.assertTrue(self.completed.is_dir())
        self.assertEqual(list(self.completed.iterdir()), [])

    def test_schema_copy_preserves_bytes_mode_and_replaces_atomically(self) -> None:
        completed.reset_completed(self.repo, self.completed)
        patched = self.root / "patched"
        patched.mkdir()
        source = patched / "config.schema.json"
        data = b'{"schema": "patched"}\r\n'
        source.write_bytes(data)
        source.chmod(0o640)

        completed.copy_schema(self.repo, self.completed, source)

        destination = self.completed / "config.schema.json"
        self.assertEqual(destination.read_bytes(), data)
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o640)
        self.assertFalse(list(self.completed.glob(".config.schema.json.tmp-*")))

        source.write_bytes(b'{"schema": "new"}')
        completed.copy_schema(self.repo, self.completed, source)
        self.assertEqual(destination.read_bytes(), b'{"schema": "new"}')

    def test_rejects_unsafe_completed_paths_and_schema_sources(self) -> None:
        with self.assertRaisesRegex(completed.CompletedOutputError, "exactly"):
            completed.reset_completed(self.repo, self.repo / "other")

        self.completed.parent.mkdir(parents=True)
        self.completed.symlink_to(self.root / "outside", target_is_directory=True)
        with self.assertRaisesRegex(completed.CompletedOutputError, "symlink"):
            completed.reset_completed(self.repo, self.completed)

    def test_missing_completed_directory_is_created_before_schema_copy(self) -> None:
        self.completed.parent.mkdir(parents=True)
        source = self.root / "patched" / "config.schema.json"
        source.parent.mkdir()
        source.write_bytes(b"{}")
        with self.assertRaisesRegex(completed.CompletedOutputError, "missing or unsafe"):
            completed.copy_schema(self.repo, self.completed, source)


if __name__ == "__main__":
    unittest.main()
