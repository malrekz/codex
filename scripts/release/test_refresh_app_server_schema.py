#!/usr/bin/env python3
"""Test staged installation without compiling Rust or fabricating release artifacts."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import refresh_app_server_schema as refresh
from release_safety import ReleaseSafetyError


EXPECTED_METHODS = {
    "fs/createFile": "FsCreateFile",
    "fs/readBoundedFile": "FsReadBoundedFile",
    "fs/ensureDirectory": "FsEnsureDirectory",
    "fs/removeFile": "FsRemoveFile",
    "fs/listBoundedDirectory": "FsListBoundedDirectory",
}


def fixture(root: Path) -> None:
    # Deliberately minimal synthetic exporter outputs for installer tests.
    files = {
        "json/ClientRequest.json": json.dumps({"enum": list(EXPECTED_METHODS)}).encode("utf-8"),
        "typescript/ClientRequest.ts": (" | ".join(json.dumps(method) for method in EXPECTED_METHODS)).encode("utf-8"),
        **{str(path): refresh.ZSTD_MAGIC + b"fixture" for path in refresh.BUNDLES},
    }
    for type_name in EXPECTED_METHODS.values():
        for suffix in ("Params", "Response"):
            files[f"json/v2/{type_name}{suffix}.json"] = b"{}"
            files[f"typescript/v2/{type_name}{suffix}.ts"] = b"// fixture"
    for relative, data in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


class SchemaRefreshTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.stage = self.root / "stage"
        self.schema = self.root / "schema"
        fixture(self.stage)
        fixture(self.schema)

    def test_equal_files_keep_timestamps_and_obsolete_files_are_removed(self) -> None:
        retained = self.schema / "json/ClientRequest.json"
        mtime = retained.stat().st_mtime_ns
        obsolete = self.schema / "json/old.json"
        obsolete.write_text("{}", encoding="utf-8")
        changed = self.stage / "typescript/ClientRequest.ts"
        updated = changed.read_text(encoding="utf-8") + "\n// updated"
        changed.write_text(updated, encoding="utf-8")
        self.assertEqual(refresh.install_generated(self.stage, self.schema), 2)
        self.assertEqual(retained.stat().st_mtime_ns, mtime)
        self.assertFalse(obsolete.exists())
        self.assertEqual(
            (self.schema / "typescript/ClientRequest.ts").read_text(encoding="utf-8"),
            updated,
        )

    def test_incomplete_or_stale_output_does_not_change_destination(self) -> None:
        expected = {name: path.read_bytes() for name, path in refresh.inventory(self.schema).items()}
        (self.stage / refresh.BUNDLES[1]).unlink()
        with self.assertRaises(ValueError):
            refresh.install_generated(self.stage, self.schema)
        self.assertEqual(
            {name: path.read_bytes() for name, path in refresh.inventory(self.schema).items()},
            expected,
        )
        fixture(self.stage)
        (self.stage / "json/ClientRequest.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "omits fs/createFile"):
            refresh.install_generated(self.stage, self.schema)

    def test_each_storage_rpc_is_required_before_installation(self) -> None:
        expected = {name: path.read_bytes() for name, path in refresh.inventory(self.schema).items()}
        self.assertEqual(refresh.PERSISTENT_FS_METHODS, EXPECTED_METHODS)
        for method, type_name in EXPECTED_METHODS.items():
            for kind in ("json", "typescript"):
                with self.subTest(method=method, kind=kind):
                    fixture(self.stage)
                    path = self.stage / (
                        "json/ClientRequest.json" if kind == "json" else "typescript/ClientRequest.ts"
                    )
                    path.write_text(
                        path.read_text(encoding="utf-8").replace(method, "fs/unrelated"),
                        encoding="utf-8",
                    )
                    with self.assertRaisesRegex(ValueError, f"omits {method}"):
                        refresh.install_generated(self.stage, self.schema)
            fixture(self.stage)
            (self.stage / f"json/v2/{type_name}Response.json").unlink()
            with self.assertRaisesRegex(ValueError, "missing generated app-server schema artifact"):
                refresh.install_generated(self.stage, self.schema)
        self.assertEqual(
            {name: path.read_bytes() for name, path in refresh.inventory(self.schema).items()},
            expected,
        )

    def test_symlink_output_is_rejected(self) -> None:
        outside = self.root / "outside"
        outside.write_bytes(b"untouched")
        (self.schema / "json/link.json").symlink_to(outside)
        with self.assertRaises(ReleaseSafetyError):
            refresh.install_generated(self.stage, self.schema)
        self.assertEqual(outside.read_bytes(), b"untouched")

    def test_invalid_job_count_fails_before_touching_checkout(self) -> None:
        with patch.object(refresh, "require_source_checkout") as checkout:
            with self.assertRaisesRegex(ValueError, "must be positive"):
                refresh.refresh(self.root, "x86_64-unknown-linux-gnu", None, 0)
            checkout.assert_not_called()

    def test_second_export_failure_preserves_existing_bundles(self) -> None:
        repo = self.root / "checkout"
        schema = repo / "codex-rs/app-server-protocol/schema"
        fixture(schema)
        expected = {name: path.read_bytes() for name, path in refresh.inventory(schema).items()}
        calls = []

        def run(command, *, cwd, env, check):
            calls.append((tuple(command), env["CODEX_APP_SERVER_SCHEMA_EXPERIMENTAL"]))
            if env["CODEX_APP_SERVER_SCHEMA_EXPERIMENTAL"] == "1":
                raise subprocess.CalledProcessError(101, command)
            fixture(Path(env["CODEX_APP_SERVER_SCHEMA_ROOT"]))

        with (
            patch.object(refresh, "require_source_checkout", return_value=repo),
            patch.object(refresh, "require_output_path", return_value=schema),
            patch.object(refresh.subprocess, "run", side_effect=run),
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                refresh.refresh(repo, "x86_64-unknown-linux-gnu", "nightly")
        self.assertEqual([mode for _, mode in calls], ["0", "1"])
        self.assertEqual(calls[0][0], calls[1][0])
        self.assertIn(refresh.EXPORT_TEST, calls[0][0])
        self.assertEqual(calls[0][0][calls[0][0].index("--jobs") + 1], "2")
        self.assertEqual(
            {name: path.read_bytes() for name, path in refresh.inventory(schema).items()},
            expected,
        )
        self.assertEqual(list(schema.parent.glob(".release-schema-*")), [])


if __name__ == "__main__":
    unittest.main()
