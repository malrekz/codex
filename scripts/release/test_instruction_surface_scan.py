#!/usr/bin/env python3
"""Regression tests for symbol-scoped scanner exclusions."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_config_instructions
import scan_instruction_surfaces


ROOT = Path(__file__).resolve().parents[2]


class InstructionSurfaceScanTests(unittest.TestCase):
    def test_current_inventory_classifies_upstream_model_surface_additions(self) -> None:
        report = scan_instruction_surfaces.scan(
            ROOT,
            ROOT / "scripts/release/instruction_inventory.json",
        )
        self.assertEqual(report["findings"], [])

    def test_environment_parameter_descriptions_and_transcript_component(self) -> None:
        inventory = ROOT / "scripts/release/instruction_inventory.json"
        registered = scan_instruction_surfaces.load_inventory(inventory)
        _, symbols, classifications = scan_instruction_surfaces.inventory_index(registered)
        handler = "codex-rs/core/src/tools/handlers/mod.rs"
        transcript = "codex-rs/guardian-context/src/preparation/transcript.rs"
        for symbol in ("LEGACY_ENVIRONMENT_ID_DESCRIPTION", "ENVIRONMENT_ID_DESCRIPTION"):
            self.assertIn((handler, symbol), symbols)
            self.assertFalse(scan_instruction_surfaces.classified(handler, classifications, symbol))
            asset = next(
                item for item in registered["static_generated_assets"]
                if item["source"] == handler and item["symbol"] == symbol
            )
            self.assertEqual(asset["override_permission"], "registry_only")
            self.assertEqual(asset["export_policy"], "source_reference_only")
            self.assertEqual(asset["config_bindings"], [])
        self.assertTrue(scan_instruction_surfaces.classified(
            transcript, classifications, "TRANSCRIPT_MESSAGE",
        ))
        self.assertFalse(scan_instruction_surfaces.classified(
            transcript, classifications, "UNREGISTERED_MESSAGE",
        ))

        # Reproduce the exact upstream declarations without requiring the
        # author's worktree to have already merged the promoted upstream tree.
        with tempfile.TemporaryDirectory(prefix="instruction-scan-environment-") as directory:
            root = Path(directory)
            handler_source = root / handler
            handler_source.parent.mkdir(parents=True)
            handler_source.write_text(
                'pub(super) const LEGACY_ENVIRONMENT_ID_DESCRIPTION: &str =\n'
                '    "Environment id from <environment_context>. Omit to use the primary environment.";\n'
                'pub(super) const ENVIRONMENT_ID_DESCRIPTION: &str =\n'
                '    "ID from <environment_context>. Required when more than one environment is attached.";\n',
                encoding="utf-8",
            )
            transcript_source = root / transcript
            transcript_source.parent.mkdir(parents=True)
            transcript_source.write_text(
                'const TRANSCRIPT_MESSAGE: &str = "transcript_message";\n'
                'const TRANSCRIPT_TOOL: &str = "transcript_tool";\n',
                encoding="utf-8",
            )
            self.assertEqual(scan_instruction_surfaces.scan(root, inventory)["findings"], [])
            with transcript_source.open("a", encoding="utf-8") as stream:
                stream.write('const UNREGISTERED_MESSAGE: &str = "new instruction";\n')
            self.assertEqual(
                scan_instruction_surfaces.scan(root, inventory)["findings"],
                [{"kind": "const", "source": transcript, "symbol": "UNREGISTERED_MESSAGE"}],
            )

    def test_protocol_constant_exclusion_does_not_hide_other_prompt_constants(self) -> None:
        with tempfile.TemporaryDirectory(prefix="instruction-scan-") as directory:
            root = Path(directory)
            source = root / "codex-rs/ext/goal/src/steering.rs"
            source.parent.mkdir(parents=True)
            source.write_text(
                'pub(crate) const GOAL_OBJECTIVE_CONTEXT: &str = "goal_objective";\n'
                'pub(crate) const UNREGISTERED_PROMPT_TEXT: &str = "model instruction";\n',
                encoding="utf-8",
            )
            inventory = root / "inventory.json"
            inventory.write_text(
                """{
  "override_assets": [],
  "static_generated_assets": [],
  "dynamic_bindings": [
    {"path": ["instruction_overrides", "tools", "descriptions", "<namespace.tool>"], "kind": "inline_string"}
  ],
  "exclusions": [],
  "scanner_exclusions": [
    {
      "pattern": "codex-rs/ext/goal/src/steering.rs",
      "symbol": "GOAL_OBJECTIVE_CONTEXT",
      "reason": "protocol context key"
    }
  ]
}
""",
                encoding="utf-8",
            )

            report = scan_instruction_surfaces.scan(root, inventory)

        self.assertEqual(
            report["findings"],
            [{
                "kind": "const",
                "source": "codex-rs/ext/goal/src/steering.rs",
                "symbol": "UNREGISTERED_PROMPT_TEXT",
            }],
        )

    def test_excluded_constant_keeps_manifest_provenance_without_materializing_bytes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="instruction-export-") as directory:
            root = Path(directory)
            source = root / "codex-rs/ext/goal/src/steering.rs"
            source.parent.mkdir(parents=True)
            source.write_text(
                'pub(crate) const GOAL_OBJECTIVE_CONTEXT: &str = "goal_objective";\n',
                encoding="utf-8",
            )
            inventory = root / "inventory.json"
            inventory.write_text(
                """{
  "override_assets": [],
  "static_generated_assets": [],
  "dynamic_bindings": [],
  "exclusions": [],
  "scanner_exclusions": [
    {
      "pattern": "codex-rs/ext/goal/src/steering.rs",
      "symbol": "GOAL_OBJECTIVE_CONTEXT",
      "reason": "protocol context key"
    }
  ]
}
""",
                encoding="utf-8",
            )
            output = root / "completed"

            manifest = export_config_instructions.export(
                repo_root=root,
                inventory_path=inventory,
                output_dir=output,
            )

        entry = next(item for item in manifest["entries"] if item["source_symbol"] == "GOAL_OBJECTIVE_CONTEXT")
        self.assertEqual(entry["source_path"], "codex-rs/ext/goal/src/steering.rs")
        self.assertEqual(entry["export_policy"], "excluded")
        self.assertFalse(entry["materialized"])


if __name__ == "__main__":
    unittest.main()
