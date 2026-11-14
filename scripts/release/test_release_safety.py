#!/usr/bin/env python3
"""Real isolated Git fixtures for branch/output refusal; never launch compilers."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_completed_output as completed
import release_safety as safety

ROOT = Path(__file__).resolve().parents[2]


class ReleaseSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="release-safety-", dir="/var/tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "authored"
        self.repo.mkdir()
        self.env = safety.git_environment() | {
            "PYTHONDONTWRITEBYTECODE": "1", "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        }
        self.git("init", "-q", "-b", "mcr/main")
        scripts = self.repo / "scripts/release"
        scripts.mkdir(parents=True)
        for path in (ROOT / "scripts/release").iterdir():
            if path.suffix in (".py", ".sh", ".pl") and not path.name.startswith("test_"):
                shutil.copy2(path, scripts / path.name)
        (scripts / "instruction_inventory.json").write_text(json.dumps({
            "schema_version": 3, "override_assets": [], "static_generated_assets": [],
            "native_bindings": [], "dynamic_bindings": [], "exclusions": [],
        }), encoding="utf-8")
        (self.repo / "codex-rs/core").mkdir(parents=True)
        (self.repo / "codex-rs/core/config.schema.json").write_text(
            '{"properties":{"patched_setting":{"type":"boolean"}}}', encoding="utf-8")
        (self.repo / "codex-rs/Cargo.toml").write_text(
            '[workspace.package]\nversion = "0.0.0"\n', encoding="utf-8")
        (self.repo / ".gitignore").write_text(".mcr/\n__pycache__/\n", encoding="utf-8")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "fixture")
        upstream = self.root / "upstream-fixture"
        self.git("worktree", "add", "-q", "--detach", str(upstream), "HEAD")
        (upstream / "upstream.txt").write_text("upstream change\n", encoding="utf-8")
        (upstream / "debian").mkdir()
        (upstream / "debian/upstream-only.txt").write_text("must not be imported\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(upstream), "add", "."], env=self.env,
                       capture_output=True, check=True, timeout=30)
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                        "-C", str(upstream), "commit", "-qm", "upstream fixture"],
                       env=self.env, capture_output=True, check=True, timeout=30)
        self.git("branch", "gitlab/mcr/main", str(subprocess.run(
            ["git", "-C", str(upstream), "rev-parse", "HEAD"], env=self.env, check=True,
            capture_output=True, encoding="utf-8", timeout=30).stdout.strip()))
        (self.repo / "debian").mkdir()
        (self.repo / "debian/authored.txt").write_text("keep authored overlay\n", encoding="utf-8")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "authored fixture")
        self.mirror = self.root / "mirror"
        self.git("worktree", "add", "-q", str(self.mirror), "gitlab/mcr/main")
        self.mirror_ref = self.git("rev-parse", "gitlab/mcr/main").stdout
        self.before = self.snapshot(self.mirror)

    def git(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-C", str(self.repo), *args],
                              env=self.env, check=True, capture_output=True, timeout=30)

    @staticmethod
    def snapshot(root: Path) -> dict[str, bytes]:
        return {str(path.relative_to(root)): path.read_bytes()
                for path in root.rglob("*") if path.is_file()}

    def tearDown(self) -> None:
        self.assertEqual(self.git("rev-parse", "gitlab/mcr/main").stdout, self.mirror_ref)
        self.assertEqual(self.snapshot(self.mirror), self.before)
        self.assertFalse((self.mirror / ".mcr").exists())
        self.assertFalse(list(self.mirror.rglob("__pycache__")))

    def invoke(self, command: list[str], *, success: bool = False,
               env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(command, cwd=self.mirror, env=env or self.env,
                                capture_output=True, encoding="utf-8", check=False, timeout=30)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_shell_entrypoints_refuse_mirror_before_tools_or_output(self) -> None:
        forbidden_log = self.root / "forbidden-tool"
        tools = self.root / "tools"
        tools.mkdir()
        # These are refusal sentinels, not compiler mocks. No test may reach them.
        for name in ("cargo", "rustc", "rustup", "make", "bazel", "clang", "cc"):
            path = tools / name
            path.write_text(f'#!/bin/sh\nprintf invoked > "{forbidden_log}"\nexit 99\n', encoding="utf-8")
            path.chmod(0o700)
        env = self.env | {"PATH": str(tools) + os.pathsep + os.environ.get("PATH", os.defpath),
                          "RELEASE_CACHE_ROOT": str(self.root / "cache")}
        for script in sorted((self.mirror / "scripts/release").glob("*.sh")):
            with self.subTest(script=script.name):
                if script.name == "common.sh":
                    command = ["bash", "-c", 'REPO_ROOT="$1"; source "$1/scripts/release/common.sh"',
                               "fixture", str(self.mirror)]
                else:
                    command = ["bash", str(script)]
                result = self.invoke(command, env=env)
                self.assertIn("refusing release writes", result.stderr)
                self.assertFalse(forbidden_log.exists())
                self.assertFalse((self.root / "cache").exists())

    def test_direct_generators_refuse_mirror_destinations(self) -> None:
        scripts = self.mirror / "scripts/release"
        output = self.mirror / ".mcr/COMPLETED"
        commands = [
            [sys.executable, str(scripts / "prepare_completed_output.py"), "reset",
             "--repo-root", str(self.mirror), "--completed-dir", str(output)],
            [sys.executable, str(scripts / "config.py"), "--repo-root", str(self.mirror)],
            [sys.executable, str(scripts / "export_config_instructions.py"), "--repo-root", str(self.repo),
             "--output-dir", str(output / "config-instructions")],
            ["perl", str(scripts / "instruct.pl"), "--repo-root", str(self.mirror)],
            [sys.executable, str(scripts / "scan_instruction_surfaces.py"), "--repo-root", str(self.repo),
             "--report", str(output / "report.json")],
            [sys.executable, str(scripts / "codex_version.py"), "set", "1.2.3"],
            [sys.executable, str(scripts / "release_workspace.py"), "lock-path",
             "--repo-root", str(self.mirror), "--cache-root", str(self.root / "cache")],
            [sys.executable, str(scripts / "rust_toolchain.py"), "--repo-root", str(self.mirror),
             "--", "cargo", "check"],
        ]
        for command in commands:
            with self.subTest(script=command[1]):
                # Prove direct Python invocation creates no mirror bytecode
                # even when the caller did not set PYTHONDONTWRITEBYTECODE.
                env = {key: value for key, value in self.env.items() if key != "PYTHONDONTWRITEBYTECODE"}
                result = self.invoke(command, env=env)
                self.assertIn("refusing release writes", result.stderr)

    def test_output_overrides_symlinks_traversal_and_git_selectors_do_not_bypass_guard(self) -> None:
        alias = self.root / "alias"
        alias.symlink_to(self.mirror, target_is_directory=True)
        for path in (alias / ".mcr/COMPLETED", self.repo / ".." / "mirror/.mcr/COMPLETED",
                     self.mirror / ".mcr/cache"):
            with self.subTest(path=path), self.assertRaises(safety.ReleaseSafetyError):
                safety.require_output_path(path, allow_detached=True)
        with self.assertRaises(safety.ReleaseSafetyError):
            safety.require_output_path(self.repo / "codex-rs/core/config.schema.json")
        result = self.invoke([sys.executable, str(ROOT / "scripts/release/release_safety.py"),
                              "source", str(self.mirror)],
                             env=self.env | {"GIT_WORK_TREE": str(self.repo),
                                             "GIT_DIR": str(self.repo / ".git")})
        self.assertIn("unset GIT_DIR", result.stderr)

    def test_cache_override_into_mirror_fails_without_creating_lock_or_directory(self) -> None:
        result = self.invoke([sys.executable, str(self.repo / "scripts/release/release_workspace.py"),
                              "lock-path", "--repo-root", str(self.repo),
                              "--cache-root", str(self.mirror / ".mcr/cache")])
        self.assertIn("outside Git worktrees", result.stderr)

    def test_cleanup_retains_attached_and_unmanaged_worktrees(self) -> None:
        unmanaged = self.root / "unmanaged"
        unmanaged.mkdir()
        (unmanaged / "keep").write_bytes(b"retain unmanaged contents")
        for path in (self.mirror, self.repo, unmanaged):
            self.invoke(["bash", "-c",
                         'REPO_ROOT="$1"; source "$1/scripts/release/common.sh"; '
                         'remove_release_scratch_worktree "$2"', "fixture", str(self.repo), str(path)],
                        success=True)
            self.assertTrue(path.is_dir())
        self.assertEqual((unmanaged / "keep").read_bytes(), b"retain unmanaged contents")

    def test_completed_outputs_belong_to_main_and_use_patched_inputs(self) -> None:
        output = self.repo / ".mcr/COMPLETED"
        completed.reset_completed(self.repo, output)
        build = self.root / "build"
        self.git("worktree", "add", "-q", "--detach", str(build), "HEAD")
        schema = build / "codex-rs/core/config.schema.json"
        schema.write_text(json.dumps({"properties": {
            "new_patched_setting": {"type": "boolean"},
            "instruction_overrides": {"type": "object", "properties": {
                "patched_file": {"type": "string"},
            }},
        }}), encoding="utf-8")
        prompt = build / "codex-rs/core/patched-prompt.md"
        prompt.write_bytes(b"Patched instruction bytes\r\n")
        (build / "scripts/release/instruction_inventory.json").write_text(json.dumps({
            "schema_version": 3, "override_assets": [{
                "target": "patched.md", "kind": "file", "source": "codex-rs/core/patched-prompt.md",
                "canonical_selector": "fixture.patched", "aliases": [],
                "actual_config_key": "instruction_overrides.patched_file", "binding_kind": "file_path",
                "config_bindings": [{"path": ["instruction_overrides", "patched_file"], "kind": "file_path"}],
                "source_kind": "bundled_file", "role": "system", "override_permission": "file_only",
                "export_policy": "original_bytes", "destination": "patched.md",
                "operator_authored": False, "placeholder": False,
            }], "static_generated_assets": [], "native_bindings": [], "dynamic_bindings": [],
            "exclusions": [],
        }), encoding="utf-8")
        completed.copy_schema(self.repo, output, schema)
        self.assertEqual((output / "config.schema.json").read_bytes(), schema.read_bytes())
        self.invoke([sys.executable, str(build / "scripts/release/config.py"),
                     "--repo-root", str(build), "--schema-path", str(schema),
                     "--output-file", str(output / "config.toml")], success=True)
        self.assertIn("new_patched_setting", (output / "config.toml").read_text(encoding="utf-8"))
        self.assertIn("$CODEX_HOME/instructions/patched.md", (output / "config.toml").read_text(encoding="utf-8"))
        self.invoke([sys.executable, str(build / "scripts/release/export_config_instructions.py"),
                     "--repo-root", str(build), "--output-dir", str(output / "config-instructions")], success=True)
        self.assertTrue((output / "config-instructions/manifest.json").is_file())
        self.assertEqual((output / "config-instructions/patched.md").read_bytes(), prompt.read_bytes())
        with self.assertRaises(safety.ReleaseSafetyError):
            safety.require_output_path(build / ".mcr/COMPLETED", allow_detached=True)
        self.assertEqual(safety.require_output_path(build / "codex-rs/Cargo.lock", allow_detached=True),
                         build / "codex-rs/Cargo.lock")

    def test_sync_preview_cannot_move_mirror_or_authored_refs(self) -> None:
        head = self.git("rev-parse", "HEAD").stdout
        self.invoke(["bash", str(self.repo / "scripts/release/mcr_sync_protected.sh"),
                     "gitlab/mcr/main"], success=True)
        self.assertEqual(self.git("rev-parse", "HEAD").stdout, head)
        self.assertEqual(self.git("status", "--porcelain").stdout, b"")

    @unittest.skipIf(os.geteuid() == 0, "sync intentionally refuses root")
    def test_explicit_sync_updates_only_authored_ref_and_preserves_overlay_and_absence(self) -> None:
        protected = self.git("rev-parse", "HEAD:debian").stdout
        head = self.git("rev-parse", "HEAD").stdout
        self.invoke(["bash", str(self.repo / "scripts/release/mcr_sync_protected.sh"),
                     "--apply", "gitlab/mcr/main"], success=True,
                    env=self.env | {"RELEASE_CACHE_ROOT": str(self.root / "sync-cache")})
        self.assertNotEqual(self.git("rev-parse", "HEAD").stdout, head)
        self.assertEqual(self.git("rev-parse", "HEAD:debian").stdout, protected)
        self.assertTrue((self.repo / "upstream.txt").is_file())
        self.assertFalse((self.repo / ".mcr").exists())
        self.assertEqual(self.git("symbolic-ref", "HEAD").stdout.strip(), safety.AUTHORING_REF.encode())
        self.assertEqual(self.git("status", "--porcelain").stdout, b"")


if __name__ == "__main__":
    unittest.main()
