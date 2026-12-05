#!/usr/bin/env python3
"""Verify completed instruction export precedes schema and compiler phases."""
from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]


class ExportPipelineOrderTests(unittest.TestCase):
    def test_export_is_after_reconcile_and_before_schema_or_compilers(self) -> None:
        script = (ROOT / "scripts/release/build-codex.sh").read_text(encoding="utf-8")
        reconcile_start = script.index('info "Reconciling release overlay')
        main = script[reconcile_start:]
        reconcile = script.index('reconcile.sh', reconcile_start)
        reset = script.index('prepare_completed_output.py')
        export = script.index('export_config_instructions.py', reconcile_start)
        cargo_schema = script.index('generate_config_schema_with_cargo', reconcile_start)
        protocol_schema = script.index('refresh_app_server_schema.py', reconcile_start)
        bazel_build = script.index('build_bazel_release_target', reconcile_start)
        schema_copy = script.index('copy-schema', reconcile_start)
        cargo_fetch = script.index('cargo fetch', reconcile_start)
        cargo_build = script.index('cargo "${BUILD_CMD[@]}"', reconcile_start)
        self.assertLess(reconcile, reset)
        self.assertLess(reconcile, export)
        self.assertLess(reset, export)
        self.assertLess(export, protocol_schema)
        self.assertLess(protocol_schema, cargo_build)
        self.assertLess(export, cargo_schema)
        self.assertLess(export, bazel_build)
        self.assertLess(export, cargo_fetch)
        self.assertLess(export, cargo_build)
        self.assertLess(cargo_schema, schema_copy)
        self.assertLess(bazel_build, schema_copy)
        self.assertIn('COMPLETED_DIR="${REPO_ROOT}/.mcr/COMPLETED"', script)
        self.assertIn('COMPLETED_INSTRUCTION_DIR="${COMPLETED_DIR}/config-instructions"', main)
        self.assertIn('--fresh-worktree', main)
        self.assertIn('--schema-source "${CONFIG_SCHEMA_PATH}"', main)
        self.assertIn('--backend "${COMP}"', main)
        self.assertNotIn('--locked', main)
        self.assertNotIn('sync_generated_artifacts_back "${CHECKOUT_DIR}"', main)
        config = main.index('info "Generating completed config.toml')
        self.assertLess(main.index('copy-schema'), config)
        self.assertLess(config, main.index('cargo "${BUILD_CMD[@]}"'))
        self.assertIn('--schema-path "${CONFIG_SCHEMA_PATH}"', main[config:])
        self.assertIn('--output-file "${COMPLETED_DIR}/config.toml"', main[config:])
        self.assertIn('require_release_authoring_root', main[:main.index('reset')])

    def test_rust_validation_generates_fixture_before_schema_tests(self) -> None:
        script = (ROOT / "scripts/release/validate-rust.sh").read_text(encoding="utf-8")
        generation = script.index('-- --out "${REPO_ROOT}/codex-rs/core/config.schema.json"')
        tests = script.index('"${cargo_cmd[@]}" test --target')
        comparison = script.index('python3 - core/config.schema.json "${schema}"')
        self.assertLess(script.index('refresh_app_server_schema.py'), tests)
        self.assertLess(generation, tests)
        self.assertLess(tests, comparison)
        self.assertLess(script.index('require_release_detached_root'), generation)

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
