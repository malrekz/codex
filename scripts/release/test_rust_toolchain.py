#!/usr/bin/env python3
"""Release orchestration regression tests; fake tools do NOT compile Rust."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PIN = "1.95.0"
TARGET = "x86_64-unknown-linux-gnu"
QUALIFIED = f"{PIN}-{TARGET}"

# Executable fixtures exercise argv, environment and process status across real
# subprocess boundaries. No external Rust toolchain or network is required.
TOOL = r'''
import json, os, pathlib, sys
name = pathlib.Path(sys.argv[0]).name
default_version = "1.95.0-nightly" if os.environ.get("FAKE_NIGHTLY") == "1" else "1.95.0"
version = os.environ.get("FAKE_" + name.upper() + "_VERSION", default_version)
if sys.argv[1:] == ["--version"]:
    print(name + " " + version + " (abcdef123 2026-01-01)")
    sys.exit(0)
if name == "rustc" and sys.argv[1:] == ["-vV"]:
    print("rustc " + version)
    print("release: " + version)
    print("host: " + os.environ.get("FAKE_RUSTC_HOST", "x86_64-unknown-linux-gnu"))
    sys.exit(0)
keys = ("RUSTUP_TOOLCHAIN", "RELEASE_RUST_TOOLCHAIN", "CARGO_BUILD_TARGET",
        "RUSTC", "RUSTDOC", "CARGO_BUILD_RUSTC", "CARGO_BUILD_RUSTDOC",
        "CARGO_HOME", "CARGO_TARGET_DIR", "RUSTUP_HOME", "RUSTC_WRAPPER",
        "CARGO_BUILD_RUSTC_WRAPPER", "SCCACHE_DIR", "SSH_AUTH_SOCK")
record = {"tool": name, "args": sys.argv[1:], "cwd": os.getcwd(),
          "env": {key: os.environ.get(key) for key in keys},
          "cargo_lock_exists": pathlib.Path(os.getcwd(), "codex-rs/Cargo.lock").exists()}
with open(os.environ["FAKE_CALL_LOG"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps(record) + "\n")
print(json.dumps(record))
if "--offline" in sys.argv and os.environ.get("FAKE_OFFLINE_FAIL") == "1":
    sys.exit(101)
sys.exit(int(os.environ.get("FAKE_COMMAND_STATUS", "0")))
'''
RUSTUP = r'''
import os, pathlib, sys
expected_toolchain = os.environ.get("FAKE_EXPECTED_TOOLCHAIN", "1.95.0-x86_64-unknown-linux-gnu")
expected = ["which", "--toolchain", expected_toolchain]
if len(sys.argv) != 5 or sys.argv[1:4] != expected:
    sys.exit("unexpected rustup invocation; tests prohibit installation/fallback")
if os.environ.get("RUSTUP_AUTO_INSTALL") != "0":
    sys.exit("automatic rustup installs must be disabled")
if os.environ.get("FAKE_MISSING_TOOLCHAIN") == "1":
    sys.exit("toolchain is not installed")
if os.environ.get("FAKE_RELATIVE_TOOL") == "1":
    print("relative/" + sys.argv[4])
else:
    print(pathlib.Path(os.environ["FAKE_TOOL_BIN"]) / sys.argv[4])
'''


class RustToolchainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="codex rust tools ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.disk_cache = Path(tempfile.mkdtemp(prefix="codex-rust-cache-", dir="/var/tmp"))
        self.addCleanup(shutil.rmtree, self.disk_cache, ignore_errors=True)
        self.repo = self.root / "repo"
        (self.repo / "codex-rs").mkdir(parents=True)
        (self.repo / "codex-rs/rust-toolchain.toml").write_text(
            f'[toolchain]\nchannel = "{PIN}"\n', encoding="utf-8"
        )
        self.scripts = self.repo / "scripts/release"
        self.scripts.mkdir(parents=True)
        for name in ("rust_toolchain.py", "linux_linker.py", "run_in_reconciled_worktree.sh", "common.sh", "release_safety.py"):
            shutil.copy2(ROOT / "scripts/release" / name, self.scripts / name)
        self.bin = self.root / "toolchain/bin"
        self.bin.mkdir(parents=True)
        self.ambient = self.root / "ambient/bin"
        self.ambient.mkdir(parents=True)
        for name in ("cargo", "rustc", "rustdoc"):
            self.executable(self.bin / name, TOOL)
            # Any accidental PATH lookup before pinning fails unmistakably.
            self.executable(self.ambient / name, 'raise SystemExit("ambient tool used")\n')
        self.executable(self.ambient / "rustup", RUSTUP)
        self.executable(self.ambient / "cc", 'print("cc (release fixture) 1.0")\n')
        self.log = self.root / "commands.jsonl"
        self.env = dict(os.environ)
        for key in ("RELEASE_RUST_TOOLCHAIN", "RELEASE_BASE_REF", "RUSTC_BOOTSTRAP"):
            self.env.pop(key, None)
        self.env.update(
            PATH=str(self.ambient) + os.pathsep + os.defpath,
            FAKE_TOOL_BIN=str(self.bin),
            FAKE_CALL_LOG=str(self.log),
            RELEASE_CACHE_ROOT=str(self.disk_cache),
            RELEASE_LINKER="system",
            RUSTUP_TOOLCHAIN="nightly",
            RUSTC="/ambient/nightly/rustc",
            RUSTDOC="/ambient/nightly/rustdoc",
            CARGO_BUILD_RUSTC="/config/nightly/rustc",
            CARGO_BUILD_RUSTDOC="/config/nightly/rustdoc",
            CARGO_HOME=str(self.root / "cargo-cache"),
            CARGO_TARGET_DIR=str(self.root / "cargo-target"),
            RUSTUP_HOME=str(self.root / "rustup-state"),
            RUSTC_WRAPPER="/usr/bin/sccache",
            CARGO_BUILD_RUSTC_WRAPPER="/usr/bin/sccache",
            SCCACHE_DIR=str(self.root / "sccache"),
            SSH_AUTH_SOCK="/run/user/1000/openssh_agent",
        )
        self.launcher = self.scripts / "rust_toolchain.py"

    @staticmethod
    def executable(path: Path, body: str) -> None:
        path.write_text(f"#!{sys.executable} -S\n" + body.lstrip(), encoding="utf-8")
        path.chmod(0o755)

    def invoke(self, *args: str, **overrides: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-S", str(self.launcher), "--repo-root", str(self.repo), *args],
            cwd=self.repo, env=self.env | overrides, encoding="utf-8", capture_output=True, check=False, timeout=30,
        )

    def assert_pinned(self, record: dict) -> None:
        env = record["env"]
        self.assertEqual(env["RUSTUP_TOOLCHAIN"], QUALIFIED)
        self.assertEqual(env["RELEASE_RUST_TOOLCHAIN"], PIN)
        self.assertEqual(env["CARGO_BUILD_TARGET"], TARGET)
        for key in ("RUSTC", "CARGO_BUILD_RUSTC"):
            self.assertEqual(env[key], str(self.bin / "rustc"))
        for key in ("RUSTDOC", "CARGO_BUILD_RUSTDOC"):
            self.assertEqual(env[key], str(self.bin / "rustdoc"))
        for key in ("CARGO_HOME", "CARGO_TARGET_DIR", "RUSTUP_HOME", "RUSTC_WRAPPER",
                    "CARGO_BUILD_RUSTC_WRAPPER", "SCCACHE_DIR", "SSH_AUTH_SOCK"):
            self.assertEqual(env[key], self.env[key])

    def test_inherited_nightly_and_compiler_overrides_are_contained(self) -> None:
        result = self.invoke("--", "cargo", "metadata", "--locked")
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout)
        self.assertEqual(record["args"], ["metadata", "--locked"])
        self.assert_pinned(record)

    def test_child_shell_raw_cargo_uses_verified_toolchain(self) -> None:
        result = self.invoke("--", "bash", "-c", 'cargo check --locked --lib -p allocative')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_pinned(json.loads(result.stdout))

    def test_exact_and_fully_qualified_pin_are_accepted(self) -> None:
        for pin in (PIN, QUALIFIED):
            with self.subTest(pin=pin):
                result = self.invoke("--toolchain", pin, "--check")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(QUALIFIED, result.stderr)
        self.assertFalse(self.log.exists())

    def test_explicit_cli_selection_takes_precedence_over_release_env(self) -> None:
        result = self.invoke("--toolchain", PIN, "--check", RELEASE_RUST_TOOLCHAIN="nightly")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_nightly_selection_is_accepted_without_auto_install(self) -> None:
        for channel in ("nightly", "nightly-2026-09-30"):
            qualified = f"{channel}-{TARGET}"
            result = self.invoke(
                "--toolchain", channel, "--check",
                FAKE_NIGHTLY="1", FAKE_EXPECTED_TOOLCHAIN=qualified,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(qualified, result.stderr)

    def test_floating_and_mismatched_selections_fail_before_tool_execution(self) -> None:
        for channel in ("stable", "beta", ""):
            with self.subTest(channel=channel):
                result = self.invoke("--toolchain", channel, "--", "cargo", "build")
                self.assertEqual(result.returncode, 1)
                self.assertIn("unsupported release toolchain", result.stderr)
        result = self.invoke("--check", RELEASE_RUST_TOOLCHAIN="nightly")
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.log.exists())

    def test_mislabeled_toolchain_is_rejected(self) -> None:
        for variable, value in (
            ("FAKE_RUSTC_VERSION", "1.95.0-nightly"),
            ("FAKE_RUSTC_VERSION", "1.101.0-nightly"),
            ("FAKE_CARGO_VERSION", "1.95.0-dev"),
            ("FAKE_RUSTDOC_VERSION", "1.96.0"),
            ("FAKE_RUSTC_HOST", "aarch64-unknown-linux-gnu"),
        ):
            with self.subTest(variable=variable, value=value):
                result = self.invoke("--", "cargo", "check", **{variable: value})
                self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(self.log.exists())

    def test_bootstrap_feature_bypass_is_rejected(self) -> None:
        for value in ("1", "allocative"):
            result = self.invoke("--check", RUSTC_BOOTSTRAP=value)
            self.assertEqual(result.returncode, 1)
            self.assertIn("unset RUSTC_BOOTSTRAP", result.stderr)
        self.assertEqual(self.invoke("--check", RUSTC_BOOTSTRAP="-1").returncode, 0)

    def test_absent_toolchain_has_no_fallback_or_install(self) -> None:
        result = self.invoke("--", "cargo", "build", FAKE_MISSING_TOOLCHAIN="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("toolchain is not installed", result.stderr)
        self.assertFalse(self.log.exists())

    def test_missing_rustup_is_reported(self) -> None:
        result = self.invoke("--check", PATH=str(self.root / "empty-path"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("rustup is required", result.stderr)

    def test_invalid_tool_path_and_nonexecutable_are_rejected(self) -> None:
        result = self.invoke("--check", FAKE_RELATIVE_TOOL="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid rustc executable", result.stderr)
        (self.bin / "rustdoc").chmod(0o644)
        self.assertEqual(self.invoke("--check").returncode, 1)

    def test_nonexact_repository_pin_is_rejected(self) -> None:
        (self.repo / "codex-rs/rust-toolchain.toml").write_text(
            '[toolchain]\nchannel = "nightly"\n', encoding="utf-8"
        )
        result = self.invoke("--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("exact stable version", result.stderr)

    def test_cargo_failure_status_is_preserved(self) -> None:
        result = self.invoke("--", "cargo", "build", FAKE_COMMAND_STATUS="101")
        self.assertEqual(result.returncode, 101, result.stderr)

    def test_arguments_are_not_reinterpreted_by_shell(self) -> None:
        argument = f"$(touch {self.root}/unexpected)"
        result = self.invoke("--", "cargo", "metadata", argument)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["args"][-1], argument)
        self.assertFalse((self.root / "unexpected").exists())

    def function(self, file: str, name: str, next_name: str) -> str:
        source = (ROOT / "scripts/release" / file).read_text(encoding="utf-8")
        return source[source.index(name + "() {"):source.index(next_name + "() {")]

    def test_build_wrapper_uses_real_launcher(self) -> None:
        function = self.function("build-codex.sh", "run_with_release_rust", "detect_rust_target_features")
        script = 'set -eu\nrun() { "$@"; }\n' + function + '\nrun_with_release_rust 1.95.0 cargo build --locked\n'
        result = subprocess.run(["/bin/bash", "-c", script], env=self.env | {"REPO_ROOT": str(self.repo)},
                                encoding="utf-8", capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_pinned(json.loads(result.stdout))

    def test_standalone_schema_generation_uses_real_launcher(self) -> None:
        function = self.function("reconcile.sh", "generate_overlay_artifacts", "sync_generated_artifacts_back")
        script = ('set -eu\nrun() { "$@"; }\ninfo() { :; }\nSYNC_GENERATED=false\n' + function
                  + '\ngenerate_overlay_artifacts "$FIXTURE_REPO"\n')
        result = subprocess.run(["/bin/bash", "-c", script], env=self.env | {"FIXTURE_REPO": str(self.repo)},
                                encoding="utf-8", capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(result.stdout)
        self.assert_pinned(record)
        self.assertEqual(record["cwd"], str(self.repo))
        self.assertNotIn("--locked", record["args"])
        self.assertEqual(record["args"][record["args"].index("--target") + 1], TARGET)
        self.assertIn("codex-write-config-schema", record["args"])

    def test_build_metadata_refresh_uses_one_registry_capable_call(self) -> None:
        source = (ROOT / "scripts/release/build-codex.sh").read_text(encoding="utf-8")
        function = source[source.index("refresh_cargo_metadata() {"):source.index("write_build_manifest() {")]
        self.assertEqual(function.count("cargo metadata"), 1)
        self.assertNotIn("--offline", function)

    def install_reconcile_fixture(self) -> None:
        # Only reconciliation is stubbed; run_in_reconciled_worktree.sh and its
        # metadata/command execution and cleanup are the actual release scripts.
        self.executable(self.scripts / "reconcile.sh", r'''
import os, pathlib, shutil, subprocess, sys
repo = pathlib.Path(__file__).resolve().parents[2]
worktree = pathlib.Path(sys.argv[sys.argv.index("--worktree-dir") + 1])
base = sys.argv[sys.argv.index("--base-ref") + 1]
if len(base) != 40 and len(base) != 64:
    raise SystemExit("fixture requires a pinned commit")
subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "worktree", "add", "--detach", str(worktree), base], check=True, capture_output=True)
(worktree / "codex-rs/Cargo.toml").write_text('[workspace]\nmembers = []\n', encoding='utf-8')
(worktree / "codex-rs/Cargo.lock").write_text('version = 4\n', encoding='utf-8')
''')
        for command in (
            ["git", "init", "-q", "-b", "mcr/main", str(self.repo)],
            ["git", "-C", str(self.repo), "add", "."],
            ["git", "-C", str(self.repo), "-c", "core.hooksPath=/dev/null",
             "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "commit", "-qm", "fixture"],
        ):
            subprocess.run(command, check=True, capture_output=True, timeout=30)

    def test_reconciled_metadata_refresh_runs_once_and_final_command_is_pinned(self) -> None:
        self.install_reconcile_fixture()
        result = subprocess.run(
            [str(self.scripts / "run_in_reconciled_worktree.sh"), "cargo", "check"],
            env=self.env | {"FAKE_OFFLINE_FAIL": "1"}, encoding="utf-8", capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertNotIn("--offline", calls[0]["args"])
        self.assertFalse(calls[0]["cargo_lock_exists"])
        self.assertEqual(calls[1]["args"], ["check"])
        for record in calls:
            self.assert_pinned(record)
        self.assertEqual(list(self.disk_cache.glob("reconcile-run.*")), [])

    def test_reconciled_explicit_base_is_pinned_before_checkout(self) -> None:
        self.install_reconcile_fixture()
        base = subprocess.check_output(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"], encoding="utf-8"
        ).strip()
        subprocess.run(["git", "-C", str(self.repo), "branch", "mirror", base],
                       check=True, capture_output=True, timeout=30)
        subprocess.run(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty",
             "-qm", "advance authored branch"],
            check=True, capture_output=True, timeout=30,
        )
        result = subprocess.run(
            [str(self.scripts / "run_in_reconciled_worktree.sh"),
             "git", "rev-parse", "HEAD"],
            env=self.env | {"RELEASE_BASE_REF": "mirror"},
            encoding="utf-8", capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), base)
        self.assertEqual(list(self.disk_cache.glob("reconcile-run.*")), [])

    def test_reconciled_missing_base_ref_fails_before_toolchain_or_checkout(self) -> None:
        self.install_reconcile_fixture()
        result = subprocess.run(
            [str(self.scripts / "run_in_reconciled_worktree.sh"), "cargo", "check"],
            env=self.env | {"RELEASE_BASE_REF": "missing-mirror"},
            encoding="utf-8", capture_output=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing reconciliation base ref", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertEqual(list(self.disk_cache.glob("reconcile-run.*")), [])

    def test_reconciled_command_failure_and_cleanup(self) -> None:
        self.install_reconcile_fixture()
        result = subprocess.run(
            [str(self.scripts / "run_in_reconciled_worktree.sh"), "bash", "-c", "exit 101"],
            env=self.env, encoding="utf-8", capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 101, result.stderr)
        self.assertEqual(list(self.disk_cache.glob("reconcile-run.*")), [])


if __name__ == "__main__":
    unittest.main()
