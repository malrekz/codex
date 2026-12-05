#!/usr/bin/env python3

import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "patches" / "release"))

import codex_version
import config as config_generator
import release_contract
import verify_release_bin_contract as bin_contract
import verify_rust_release_source_contract as rust_source_contract


ROOT = Path(__file__).resolve().parents[2]


class ReleaseToolsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.execution_root = self.root / "execroot"
        self.output_base = self.root / "output-base"
        self.execution_root.mkdir()
        self.output_base.mkdir()
        self.bins_file = self.root / "release-bins.txt"
        self.bins_file.write_text("alpha\nbeta\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def output(self, relative_path: str, *, executable: bool = True) -> Path:
        path = self.execution_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(relative_path.encode())
        path.chmod(0o755 if executable else 0o644)
        return path

    def resolve(self, paths: list[Path]) -> list[tuple[str, Path]]:
        outputs_file = self.root / "outputs.txt"
        outputs_file.write_text(
            "INFO: ignored\n" + "\n".join(map(str, paths)) + "\n",
            encoding="utf-8",
        )
        return release_contract.resolve_bazel_release_outputs(
            self.execution_root,
            self.output_base,
            outputs_file,
            self.bins_file,
        )

    def test_bazel_output_contract(self) -> None:
        alpha = self.output("bazel-out/opt/bin/pkg/alpha")
        alpha_two = self.output("bazel-out/opt/bin/pkg-two/alpha")
        beta = self.output("bazel-out/opt/bin/pkg/beta")
        extra = self.output("bazel-out/opt/bin/pkg/extra")
        metadata = self.output(
            "bazel-out/opt/bin/pkg/alpha.metadata",
            executable=False,
        )
        relative = lambda path: path.relative_to(self.execution_root)

        self.assertEqual(
            self.resolve([relative(alpha), relative(beta), relative(metadata)]),
            [("alpha", alpha), ("beta", beta)],
        )
        cases = (
            ([relative(alpha)], "missing executable"),
            (
                [relative(alpha), relative(alpha_two), relative(beta)],
                "multiple executable",
            ),
            (
                [relative(alpha), relative(beta), relative(extra)],
                "unexpected executable",
            ),
        )
        for paths, error_pattern in cases:
            with self.subTest(error_pattern=error_pattern):
                with self.assertRaisesRegex(ValueError, error_pattern):
                    self.resolve(paths)

    def test_inference_config_example_uses_schema_defaults(self) -> None:
        defaults = {
            "enabled": True,
            "max_in_flight": 8,
            "reserved_interactive": 2,
            "background_limit": 2,
            "queue_limit": 128,
            "congestion_threshold_ms": 250,
        }
        schema = {
            "type": "object",
            "properties": {"inference": {"$ref": "#/definitions/InferenceToml"}},
            "definitions": {
                "InferenceToml": {
                    "type": "object",
                    "properties": {
                        **{
                            key: {
                                "type": "boolean" if isinstance(value, bool) else "integer",
                                "default": value,
                            }
                            for key, value in defaults.items()
                        },
                        "adaptive_priority": {"$ref": "#/definitions/AdaptivePriorityToml"},
                    },
                },
                "AdaptivePriorityToml": {
                    "type": "object",
                    "properties": {"enabled": {"type": "boolean", "default": False}},
                },
            },
        }
        rendered = config_generator.render_config(
            schema, self.root / "config.schema.json", self.root, {}, {}
        )
        self.assertIn("# [inference]", rendered)
        self.assertIn("# [inference.adaptive_priority]", rendered)
        self.assertEqual(tomllib.loads("\n".join(rendered)), {})
        # Activate only the generated assignments and headers, leaving prose
        # comments alone. The result must be the documented default policy.
        uncommented = [
            line[2:]
            for line in rendered
            if line.startswith("# [")
            or any(line.startswith(f"# {key} = ") for key in defaults)
        ]
        self.assertEqual(
            tomllib.loads("\n".join(uncommented)),
            {"inference": {**defaults, "adaptive_priority": {"enabled": False}}},
        )

    def test_workspace_version_updates_lockfile_without_cargo(self) -> None:
        cargo_toml = self.root / "Cargo.toml"
        cargo_lock = self.root / "Cargo.lock"
        cargo_toml.write_text(
            '[workspace]\nmembers = ["alpha"]\n\n[workspace.package]\n'
            'version = "0.0.0"\n',
            encoding="utf-8",
        )
        (self.root / "alpha").mkdir()
        (self.root / "alpha" / "Cargo.toml").write_text(
            '[package]\nname = "alpha"\nversion.workspace = true\n',
            encoding="utf-8",
        )
        cargo_lock.write_text(
            'version = 4\n\n[[package]]\nname = "alpha"\nversion = "0.0.0"\n\n'
            '[[package]]\nname = "registry-package"\nversion = "9.9.9"\n'
            'source = "registry+https://example.invalid/index"\n',
            encoding="utf-8",
        )

        codex_version.set_workspace_version(cargo_toml, cargo_lock, "1.2.3")

        self.assertEqual(codex_version.read_workspace_version(cargo_toml), "1.2.3")
        packages = {
            package["name"]: package
            for package in tomllib.loads(cargo_lock.read_text(encoding="utf-8"))["package"]
        }
        self.assertEqual(packages["alpha"]["version"], "1.2.3")
        self.assertEqual(packages["registry-package"]["version"], "9.9.9")

    def test_make_verify_and_test_share_selected_base(self) -> None:
        environment = os.environ.copy()
        for name in (
            "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEOVERRIDES",
            "RELEASE_TEST_BASE_REF", "RELEASE_PATCH_TEST_BASE_REF", "RELEASE_BASE_REF",
        ):
            environment.pop(name, None)

        def dry_run(target: str, *assignments: str) -> str:
            result = subprocess.run(
                ["make", "--no-print-directory", "-n", target, *assignments],
                cwd=ROOT,
                env=environment,
                check=True,
                capture_output=True,
                encoding="utf-8",
                timeout=30,
            )
            return result.stdout

        # A shallow CI checkout may have only HEAD. An explicitly pinned
        # validation base must reach both paths, without executing a build.
        revision = "0123456789abcdef0123456789abcdef01234567"
        for base, assignments in (
            ("HEAD", ()),
            (revision, (f"RELEASE_TEST_BASE_REF={revision}",)),
        ):
            with self.subTest(base=base):
                self.assertIn(
                    f'RELEASE_PATCH_TEST_BASE_REF="{base}"', dry_run("verify", *assignments)
                )
                self.assertIn(f'RELEASE_BASE_REF="{base}"', dry_run("test", *assignments))

        # Keep the existing explicit patch-only override available.
        self.assertIn(
            'RELEASE_PATCH_TEST_BASE_REF="HEAD"',
            dry_run("verify", f"RELEASE_TEST_BASE_REF={revision}",
                    "RELEASE_PATCH_TEST_BASE_REF=HEAD"),
        )

    def test_make_compilation_backend_routing(self) -> None:
        environment = os.environ.copy()
        environment.pop("COMP", None)
        environment.pop("RELEASE_JOBS", None)
        environment.pop("RELEASE_TOOLCHAIN", None)
        environment.pop("RUSTUP_TOOLCHAIN", None)
        environment.pop("RELEASE_CARGO_CODEGEN_UNITS", None)
        environment.pop("RELEASE_CARGO_DEBUG", None)
        environment.pop("RELEASE_CARGO_JOBS", None)
        environment.pop("RELEASE_CARGO_LTO", None)
        environment.pop("RELEASE_CARGO_OPT_LEVEL", None)
        environment.pop("RELEASE_RUSTC_THREADS", None)
        cases = (
            (None, "cargo", True, False),
            ("both", "both", True, True),
            ("bazel", "bazel", False, True),
            ("cargo", "cargo", True, False),
        )
        for requested_mode, expected_mode, has_cargo, has_bazel in cases:
            command = [
                "make",
                "--no-print-directory",
                "-n",
                "build",
                "VERSION=1.2.3",
                "RELEASE_BAZEL_TARGET=//bazel/release:release-binaries",
            ]
            if requested_mode is not None:
                command.append(f"COMP={requested_mode}")
            with self.subTest(mode=requested_mode or "default"):
                result = subprocess.run(
                    command,
                    cwd=ROOT,
                    env=environment,
                    check=True,
                    capture_output=True,
                    encoding="utf-8",
                )
                output = result.stdout
                self.assertIn(f'--comp "{expected_mode}"', output)
                self.assertIn('--version "1.2.3"', output)
                self.assertIn('--target-cpu "native"', output)
                self.assertIn('--jobs "2"', output)
                self.assertEqual('--toolchain "nightly"' in output, has_cargo)
                self.assertEqual(
                    '--bazel-target "//bazel/release:release-binaries"' in output,
                    has_bazel,
                )
                self.assertEqual(
                    '--rustc-threads "1"' in output,
                    has_cargo,
                )
                self.assertEqual('--cargo-jobs "2"' in output, has_cargo)
                self.assertEqual(
                    '--cargo-lto "thin"' in output,
                    has_cargo,
                )
                self.assertEqual(
                    '--cargo-opt-level "3"' in output,
                    has_cargo,
                )
                self.assertEqual(
                    '--cargo-debug "none"' in output,
                    has_cargo,
                )
                self.assertEqual(
                    '--cargo-codegen-units "1"' in output,
                    has_cargo,
                )
                self.assertIn("codex.tar.gz", output)
                self.assertIn("config.schema.json", output)

    def test_make_backend_aliases_select_the_requested_backend(self) -> None:
        for target, expected in (("build-cargo", "cargo"), ("build-bazel", "bazel"),
                                 ("build-both", "both")):
            with self.subTest(target=target):
                result = subprocess.run(
                    ["make", "--no-print-directory", "-n", target, "VERSION=1.2.3"],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                    encoding="utf-8",
                )
                self.assertIn(f'--comp "{expected}"', result.stdout)

    def test_make_rustup_toolchain_is_forwarded_to_release_wrapper(self) -> None:
        result = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-n",
                "build",
                "VERSION=1.2.3",
                "RUSTUP_TOOLCHAIN=1.95.0",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        self.assertIn('--toolchain "1.95.0"', result.stdout)

    def test_make_rustc_threads_override(self) -> None:
        result = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-n",
                "build",
                "COMP=cargo",
                "VERSION=1.2.3",
                "RELEASE_RUSTC_THREADS=2",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        self.assertIn('--rustc-threads "2"', result.stdout)

    def test_make_cargo_jobs_are_bounded_independently(self) -> None:
        default_result = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-n",
                "build",
                "COMP=cargo",
                "VERSION=0.147.0",
                "RELEASE_JOBS=2",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        self.assertIn('--jobs "2"', default_result.stdout)
        self.assertIn('--cargo-jobs "2"', default_result.stdout)

        override_result = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-n",
                "build",
                "COMP=cargo",
                "VERSION=0.147.0",
                "RELEASE_JOBS=2",
                "RELEASE_CARGO_JOBS=2",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        self.assertIn('--cargo-jobs "2"', override_result.stdout)

    def test_make_cargo_profile_defaults_and_can_be_overridden(self) -> None:
        default_result = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-n",
                "build",
                "COMP=cargo",
                "VERSION=0.147.0",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        self.assertIn('--cargo-lto "thin"', default_result.stdout)
        self.assertIn('--cargo-opt-level "3"', default_result.stdout)
        self.assertIn('--cargo-debug "none"', default_result.stdout)
        self.assertIn('--cargo-codegen-units "1"', default_result.stdout)

        override_result = subprocess.run(
            [
                "make",
                "--no-print-directory",
                "-n",
                "build",
                "COMP=cargo",
                "VERSION=0.147.0",
                "RELEASE_CARGO_LTO=fat",
                "RELEASE_CARGO_OPT_LEVEL=2",
                "RELEASE_CARGO_DEBUG=line-tables-only",
                "RELEASE_CARGO_CODEGEN_UNITS=1",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
        )

        self.assertIn('--cargo-lto "fat"', override_result.stdout)
        self.assertIn('--cargo-opt-level "2"', override_result.stdout)
        self.assertIn('--cargo-debug "line-tables-only"', override_result.stdout)
        self.assertIn('--cargo-codegen-units "1"', override_result.stdout)

    def test_debian_copyright_lists_release_patch_series(self) -> None:
        patch_files, _, _ = release_contract.resolve_patch_series(
            ROOT / "debian/patches",
            ROOT / "debian/patches/series",
            strict=True,
        )
        copyright_data = (ROOT / "debian/copyright").read_bytes()
        missing_paths = [
            str(patch.relative_to(ROOT))
            for patch in patch_files
            if str(patch.relative_to(ROOT)).encode() not in copyright_data
        ]

        self.assertEqual(missing_paths, [])


class BazelOverlayContractTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "BUILD.bazel").write_text("", encoding="utf-8")
        self.source = self.root / "defs.bzl"

    def test_rejects_missing_transitive_package_and_load_file(self) -> None:
        self.source.write_text(
            'load("//bazel/extensions:release.bzl", "release")\n', encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "missing local Bazel package"):
            bin_contract.verify_local_bazel_inputs(self.root)
        package = self.root / "bazel/extensions"
        package.mkdir(parents=True)
        (package / "BUILD.bazel").write_text("", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing local Starlark file"):
            bin_contract.verify_local_bazel_inputs(self.root)
        extension = package / "release.bzl"
        extension.write_text('load("//:missing.bzl", "rule")\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "//:missing.bzl"):
            bin_contract.verify_local_bazel_inputs(self.root)
        (self.root / "missing.bzl").write_text("", encoding="utf-8")
        bin_contract.verify_local_bazel_inputs(self.root)

    def test_ignores_comments_external_labels_and_builtin_packages(self) -> None:
        self.source.write_text(
            '# load("//missing:rule.bzl", "rule")\n'
            'load("@external//missing:rule.bzl", "rule")\n'
            'labels = ["//conditions:default", "//visibility:public", '
            '"//command_line_option:platforms"]\n', encoding="utf-8"
        )
        bin_contract.verify_local_bazel_inputs(self.root)

    def test_rejects_path_traversal_in_local_labels(self) -> None:
        for label in ("//../outside:rule.bzl", "//:../outside.bzl", "//:/outside.bzl", "///outside:rule.bzl"):
            with self.subTest(label=label):
                self.source.write_text(f'load("{label}", "rule")\n', encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "invalid local Bazel label"):
                    bin_contract.verify_local_bazel_inputs(self.root)

    def test_accepts_build_filename_and_excludes_generated_directories(self) -> None:
        (self.root / "BUILD.bazel").rename(self.root / "BUILD")
        self.source.write_text('labels = ["//:target"]\n', encoding="utf-8")
        for name in (".git", "target", "node_modules"):
            directory = self.root / name
            directory.mkdir()
            (directory / "BUILD.bazel").write_text(
                'load("//missing:rule.bzl", "rule")\n', encoding="utf-8"
            )
        bin_contract.verify_local_bazel_inputs(self.root)


class RustReleaseSourceContractTest(unittest.TestCase):
    def setUp(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.root = Path(temp_dir.name)
        self.source = '#![recursion_limit = "256"]\n\nfn main() {}\n'
        self.paths = [
            self.root / "codex-rs" / crate / "src" / "main.rs"
            for crate in ("cli", "exec", "tui", "app-server")
        ]
        for path in self.paths:
            path.parent.mkdir(parents=True)
            path.write_text(self.source, encoding="utf-8")

    def test_accepts_guarded_release_binary_roots(self) -> None:
        errors: list[str] = []
        rust_source_contract.verify_release_binary_recursion_limits(self.root, errors)
        self.assertEqual(errors, [])

    def test_rejects_unguarded_binary_despite_guarded_library(self) -> None:
        cases = (
            "fn main() {}\n",
            self.source.replace('"256"', '"128"'),
            "// " + self.source,
            self.source.replace(
                '#![recursion_limit = "256"]',
                '#![cfg_attr(test, recursion_limit = "256")]',
            ),
            "",
        )
        for path in self.paths:
            path.with_name("lib.rs").write_text(
                '#![recursion_limit = "256"]\n', encoding="utf-8"
            )
            for source in cases:
                with self.subTest(path=path.relative_to(self.root), source=source):
                    path.write_text(source, encoding="utf-8")
                    errors: list[str] = []
                    rust_source_contract.verify_release_binary_recursion_limits(
                        self.root, errors
                    )
                    self.assertEqual(len(errors), 1, errors)
                    self.assertIn(str(path), errors[0])
            path.write_text(self.source, encoding="utf-8")

    def test_memory_write_io_features_must_be_direct_dependencies(self) -> None:
        manifest = self.root / rust_source_contract.MEMORY_WRITE_MANIFEST
        manifest.parent.mkdir(parents=True, exist_ok=True)
        for features, valid in (
            ('["fs", "io-util"]', True),
            ('["fs"]', False),
            ('["io-util"]', False),
        ):
            with self.subTest(features=features):
                manifest.write_text(
                    f'[dependencies]\ntokio = {{ workspace = true, features = {features} }}\n',
                    encoding="utf-8",
                )
                errors: list[str] = []
                rust_source_contract.verify_memory_write_io_features(self.root, errors)
                self.assertEqual(not errors, valid)

    def test_runtime_consumer_scan_excludes_validation_and_tests(self) -> None:
        typed = self.root / "codex-rs/config/src/instruction_overrides.rs"
        validator = self.root / "codex-rs/core/src/config/instruction_overrides.rs"
        test = self.root / "codex-rs/core/src/tools/prompt_tests.rs"
        runtime = self.root / "codex-rs/core/src/tools/runtime.rs"
        for path, value in (
            (typed, '"typed"'),
            (validator, '"validation"'),
            (test, '"test"'),
            (runtime, '"valid" "unrelated.prefix"'),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8")
        bindings = {"typed", "validation", "test", "valid", "unrelated"}
        missing = rust_source_contract.find_missing_runtime_keys(self.root, typed, bindings)
        self.assertEqual(missing, bindings - {"valid"})

    def test_tool_runtime_contract_cannot_silently_disappear(self) -> None:
        errors: list[str] = []
        methods = rust_source_contract.core_tool_runtime_methods(
            "pub(crate) trait CoreToolRuntime {\n    fn foo(&self);\n}\n\nimpl Other {}\n",
            errors,
        )
        self.assertEqual(methods, {"foo"})
        self.assertEqual(errors, [])
        for registry in ("", "pub(crate) trait CoreToolRuntime {\n}\n"):
            errors = []
            self.assertEqual(rust_source_contract.core_tool_runtime_methods(registry, errors), set())
            self.assertEqual(len(errors), 1)

    def test_rejects_missing_binary_root(self) -> None:
        for path in self.paths:
            with self.subTest(path=path.relative_to(self.root)):
                path.unlink()
                errors: list[str] = []
                rust_source_contract.verify_release_binary_recursion_limits(
                    self.root, errors
                )
                self.assertIn(f"missing source file: {path}", errors)
                path.write_text(self.source, encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
