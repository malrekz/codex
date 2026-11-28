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
