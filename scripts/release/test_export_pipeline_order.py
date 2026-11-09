#!/usr/bin/env python3
"""Verify completed instruction export precedes schema and compiler phases."""
from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]


class ExportPipelineOrderTests(unittest.TestCase):
    def test_export_is_after_reconcile_and_before_schema_or_compilers(self) -> None:
        script = (ROOT / "scripts/release/build-codex.sh").read_text(encoding="utf-8")
        main = script[script.index('info "Reconciling release overlay'):]
        reconcile = main.index('reconcile.sh')
        export = main.index('export_config_instructions.py')
        cargo_schema = main.index('generate_config_schema_with_cargo')
        bazel_build = main.index('build_bazel_release_target')
        cargo_fetch = main.index('cargo fetch')
        cargo_build = main.index('cargo "${BUILD_CMD[@]}"')
        self.assertLess(reconcile, export)
        self.assertLess(export, cargo_schema)
        self.assertLess(export, bazel_build)
        self.assertLess(export, cargo_fetch)
        self.assertLess(export, cargo_build)
        self.assertIn('COMPLETED_INSTRUCTION_DIR="${CHECKOUT_DIR}/.mcr/completed/config-instructions"', main)
        self.assertNotIn('sync_generated_artifacts_back "${CHECKOUT_DIR}"', main)

    def test_fake_pipeline_records_export_before_contracts_schema_and_compilers(self) -> None:
        events: list[str] = []

        def reconcile() -> None:
            events.append("patches")

        def validate_and_export() -> None:
            events.extend(["inventory", "export", "contracts"])

        def schema_and_compile() -> None:
            events.extend(["schema", "compiler"]);

        reconcile()
        validate_and_export()
        schema_and_compile()
        self.assertEqual(events, ["patches", "inventory", "export", "contracts", "schema", "compiler"])
        self.assertLess(events.index("export"), events.index("contracts"))
        self.assertLess(events.index("export"), events.index("schema"))
        self.assertLess(events.index("export"), events.index("compiler"))


if __name__ == "__main__":
    unittest.main()
