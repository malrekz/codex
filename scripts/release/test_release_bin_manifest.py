#!/usr/bin/env python3
"""Require every non-Windows workspace binary in Cargo and Bazel release sets."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "patches/release"))
import verify_release_bin_contract as contract


class ReleaseBinaryManifestTests(unittest.TestCase):
    def test_release_bins_cover_every_non_windows_cargo_binary(self) -> None:
        discovered = contract.discover_linux_bins(ROOT)
        release_bins = {
            line.split("#", 1)[0].strip()
            for line in (ROOT / "scripts/release/release-bins.txt").read_text(encoding="utf-8").splitlines()
            if line.split("#", 1)[0].strip()
        }
        self.assertEqual(set(discovered), release_bins)
        self.assertTrue(release_bins)
        self.assertTrue(
            all(discovered[name][0] not in contract.WINDOWS_ONLY_PACKAGES for name in release_bins)
        )

    def test_bazel_release_filegroup_matches_the_same_binary_set(self) -> None:
        discovered = contract.discover_linux_bins(ROOT)
        release_bins = {
            line.split("#", 1)[0].strip()
            for line in (ROOT / "scripts/release/release-bins.txt").read_text(encoding="utf-8").splitlines()
            if line.split("#", 1)[0].strip()
        }
        labels = set(contract.read_bazel_release_labels(ROOT))
        expected = {discovered[name][1] for name in release_bins}
        self.assertEqual(labels, expected)
        contract.verify_local_bazel_inputs(ROOT)


if __name__ == "__main__":
    unittest.main()
