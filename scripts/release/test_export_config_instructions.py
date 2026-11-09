#!/usr/bin/env python3
"""Fixture coverage for the byte-preserving completed instruction exporter."""
from __future__ import annotations

import json
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_config_instructions as exporter


class ExporterFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="instruction-export-")
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        (self.repo / "debian/patches").mkdir(parents=True)
        (self.repo / "debian/patches/series").write_text("", encoding="utf-8")
        self.output = self.root / "checkout/.mcr/completed/config-instructions"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write_inventory(self, assets: list[dict], *, native: list[dict] | None = None) -> Path:
        path = self.repo / "scripts/release/instruction_inventory.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "schema_version": 3,
                    "override_assets": assets,
                    "static_generated_assets": [],
                    "native_bindings": native or [],
                    "dynamic_bindings": [],
                    "exclusions": [],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        return path

    def asset(self, selector: str, source: str, destination: str, **extra: object) -> dict:
        return {
            "target": destination,
            "kind": "file",
            "source": source,
            "canonical_selector": selector,
            "aliases": [],
            "actual_config_key": f"instruction_overrides.{selector.replace('.', '_')}_file",
            "binding_kind": "file_path",
            "source_kind": "bundled_file",
            "role": "fixture",
            "override_permission": "file_only",
            "export_policy": "original_bytes",
            "destination": destination,
            "operator_authored": False,
            "placeholder": False,
            **extra,
        }

    def export(self, inventory: Path | None = None) -> dict:
        return exporter.export(
            repo_root=self.repo,
            inventory_path=inventory or self.repo / "scripts/release/instruction_inventory.json",
            output_dir=self.output,
        )

    def test_exact_bytes_crlf_missing_newline_and_empty_file(self) -> None:
        files = {
            "crlf.md": b"one\r\ntwo\r\n",
            "no-final-newline.md": b"three\r\nfour",
            "empty.md": b"",
        }
        for name, data in files.items():
            path = self.repo / name
            path.write_bytes(data)
        inventory = self.write_inventory([
            self.asset("fixture.crlf", "crlf.md", "crlf.md"),
            self.asset("fixture.no_final_newline", "no-final-newline.md", "no-final-newline.md"),
            self.asset("fixture.empty", "empty.md", "empty.md"),
        ])
        manifest = self.export(inventory)
        for name, data in files.items():
            self.assertEqual((self.output / name).read_bytes(), data)
        by_selector = {entry["selector"]: entry for entry in manifest["entries"]}
        self.assertEqual(by_selector["fixture.crlf"]["byte_length"], len(files["crlf.md"]))
        self.assertEqual(by_selector["fixture.no_final_newline"]["byte_length"], len(files["no-final-newline.md"]))

    def test_embedded_const_exports_resolved_prompt_bytes_without_hashes(self) -> None:
        included = self.repo / "included.md"
        included.write_bytes(b"included\r\nwithout-final-newline")
        source = self.repo / "prompt.rs"
        source.write_text(
            'const STATIC_PROMPT: &str = concat!("prefix ", include_str!("included.md"));\n',
            encoding="utf-8",
        )
        inventory = self.write_inventory([
            self.asset(
                "fixture.embedded",
                "prompt.rs",
                "embedded.md",
                kind="const",
                source_kind="embedded_const",
                export_policy="source_reference_only",
                symbol="STATIC_PROMPT",
            )
        ])
        manifest = self.export(inventory)
        self.assertEqual(
            (self.output / "embedded.md").read_bytes(),
            b"prefix included\r\nwithout-final-newline",
        )
        item = manifest["entries"][0]
        self.assertTrue(item["materialized"])
        self.assertEqual(item["byte_length"], len(b"prefix included\r\nwithout-final-newline"))
        self.assertNotIn("sha256", json.dumps(manifest))

    def test_dynamic_source_reference_does_not_fabricate_prompt_content(self) -> None:
        source = self.repo / "dynamic.rs"
        source.write_text("fn dynamic_prompt() -> String { String::new() }\n", encoding="utf-8")
        inventory = self.write_inventory([
            self.asset(
                "fixture.dynamic",
                "dynamic.rs",
                "dynamic.md",
                kind="function",
                source_kind="embedded_function",
                export_policy="source_reference_only",
                symbol="dynamic_prompt",
            )
        ])
        manifest = self.export(inventory)
        item = manifest["entries"][0]
        self.assertFalse(item["materialized"])
        self.assertIsNone(item["byte_length"])
        self.assertFalse((self.output / "dynamic.md").exists())

    def test_duplicate_selector_and_destination_fail_closed(self) -> None:
        first = self.asset("fixture.one", "one.md", "same.md")
        second = self.asset("fixture.one", "two.md", "other.md")
        (self.repo / "one.md").write_bytes(b"1")
        (self.repo / "two.md").write_bytes(b"2")
        inventory = self.write_inventory([first, second])
        with self.assertRaisesRegex(exporter.ExportError, "duplicate selector"):
            self.export(inventory)
        second["canonical_selector"] = "fixture.two"
        second["destination"] = "same.md"
        second["target"] = "same.md"
        inventory = self.write_inventory([first, second])
        with self.assertRaisesRegex(exporter.ExportError, "duplicate destination"):
            self.export(inventory)

    def test_traversal_absolute_and_symlink_inputs_are_rejected(self) -> None:
        source = self.repo / "source.md"
        source.write_bytes(b"source")
        inventory = self.write_inventory([self.asset("fixture.path", "source.md", "../escape.md")])
        with self.assertRaisesRegex(exporter.ExportError, "relative without traversal"):
            self.export(inventory)
        inventory = self.write_inventory([self.asset("fixture.path", "source.md", "/absolute.md")])
        with self.assertRaisesRegex(exporter.ExportError, "relative without traversal"):
            self.export(inventory)
        source.unlink()
        source.symlink_to(self.root / "outside.md")
        (self.root / "outside.md").write_bytes(b"outside")
        inventory = self.write_inventory([self.asset("fixture.symlink", "source.md", "source.md")])
        with self.assertRaisesRegex(exporter.ExportError, "symlink"):
            self.export(inventory)
        alias = self.root / "alias"
        alias.symlink_to(self.root / "real", target_is_directory=True)
        inventory = self.write_inventory([self.asset("fixture.output_symlink", "outside.md", "out.md")])
        (self.repo / "outside.md").write_bytes(b"ok")
        with self.assertRaisesRegex(exporter.ExportError, "symlink"):
            exporter.export(repo_root=self.repo, inventory_path=inventory, output_dir=alias / "out")

    def test_missing_and_oversized_sources_include_selector(self) -> None:
        inventory = self.write_inventory([self.asset("fixture.missing", "missing.md", "missing.md")])
        with self.assertRaisesRegex(exporter.ExportError, "fixture.missing"):
            self.export(inventory)
        (self.repo / "large.md").write_bytes(b"12345")
        inventory = self.write_inventory([self.asset("fixture.large", "large.md", "large.md")])
        old_limit = exporter.MAX_FILE_BYTES
        exporter.MAX_FILE_BYTES = 4
        try:
            with self.assertRaisesRegex(exporter.ExportError, "fixture.large"):
                self.export(inventory)
        finally:
            exporter.MAX_FILE_BYTES = old_limit

    def test_source_growth_during_read_fails_closed(self) -> None:
        source = self.repo / "growing.md"
        source.write_bytes(b"012345")
        inventory = self.write_inventory([self.asset("fixture.growing", "growing.md", "growing.md")])
        original_read = exporter.os.read
        calls = 0

        def read_and_grow(fd: int, size: int) -> bytes:
            nonlocal calls
            data = original_read(fd, size)
            calls += 1
            if calls == 1:
                source.write_bytes(b"0123456789")
            elif not data:
                source.write_bytes(b"01234567890123456789")
            return data

        old_chunk_size = exporter._READ_CHUNK
        exporter._READ_CHUNK = 2
        try:
            with mock.patch.object(exporter.os, "read", side_effect=read_and_grow):
                with self.assertRaisesRegex(exporter.ExportError, "fixture.growing.*changed while it was read"):
                    self.export(inventory)
        finally:
            exporter._READ_CHUNK = old_chunk_size

    def test_custom_codex_home_override_and_operator_metadata(self) -> None:
        codex_home = self.root / "codex-home"
        codex_home.mkdir()
        (codex_home / "custom.md").write_bytes(b"custom\r\n")
        assets = [
            self.asset("fixture.custom", "$CODEX_HOME/custom.md", "custom.md", operator_authored=True),
            {
                "target": "operator.md",
                "kind": "generated",
                "generated_key": "operator_authored",
                "canonical_selector": "fixture.operator",
                "aliases": ["fixture.operator_alias"],
                "actual_config_key": "instruction_overrides.operator_file",
                "binding_kind": "file_path",
                "source_kind": "operator_authored",
                "role": "fixture",
                "override_permission": "file_only",
                "export_policy": "excluded",
                "destination": "operator.md",
                "operator_authored": True,
                "placeholder": True,
                "exclusion_reason": "fixture requires user content",
            },
        ]
        inventory = self.write_inventory(assets)
        manifest = exporter.export(
            repo_root=self.repo,
            inventory_path=inventory,
            output_dir=self.output,
            codex_home=codex_home,
        )
        self.assertEqual((self.output / "custom.md").read_bytes(), b"custom\r\n")
        operator = next(entry for entry in manifest["entries"] if entry["selector"] == "fixture.operator")
        self.assertTrue(operator["operator_authored"])
        self.assertTrue(operator["placeholder"])
        self.assertEqual(operator["exclusion_reason"], "fixture requires user content")

    def test_stale_cleanup_atomic_replacement_and_idempotence(self) -> None:
        source = self.repo / "source.md"
        source.write_bytes(b"first")
        inventory = self.write_inventory([self.asset("fixture.source", "source.md", "source.md")])
        first = self.export(inventory)
        old_inode = self.output.stat().st_ino
        (self.output / "stale.md").write_bytes(b"stale")
        source.write_bytes(b"second")
        second = self.export(inventory)
        self.assertNotEqual(old_inode, self.output.stat().st_ino)
        self.assertFalse((self.output / "stale.md").exists())
        entry = next(item for item in second["entries"] if item["selector"] == "fixture.source")
        self.assertEqual(entry["byte_length"], len(b"second"))
        self.assertEqual((self.output / "source.md").read_bytes(), b"second")
        self.assertFalse(list(self.output.parent.glob(".config-instructions.tmp-*")))
        self.assertFalse(list(self.output.parent.glob(".config-instructions.old-*")))
        third = self.export(inventory)
        for key in ("schema_version", "exporter_version", "source_identity", "patch_series_identity", "entries"):
            self.assertEqual(second[key], third[key])
        self.assertTrue(first["entries"])

    def test_native_keys_and_exclusions_are_recorded_without_fabrication(self) -> None:
        native = [{
            "selector": "native.model_instructions_file",
            "aliases": ["model_instructions"],
            "actual_config_key": "model_instructions_file",
            "binding_kind": "file_path",
            "source_kind": "native_configuration",
            "export_policy": "excluded",
            "operator_authored": True,
            "placeholder": False,
            "exclusion_reason": "native user source",
        }]
        inventory = self.write_inventory([], native=native)
        manifest = self.export(inventory)
        item = manifest["entries"][0]
        self.assertEqual(item["configuration_key"], "model_instructions_file")
        self.assertEqual(item["actual_config_key"], "model_instructions_file")
        self.assertEqual(item["export_policy"], "excluded")


if __name__ == "__main__":
    unittest.main()
