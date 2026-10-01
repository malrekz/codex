#!/usr/bin/env python3
"""Real Git/lock regressions for reusable release workspaces; no compiler fixtures."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_workspace as workspace

ROOT = Path(__file__).resolve().parents[2]


class ReleaseWorkspaceTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = Path(os.environ.get("RELEASE_CACHE_ROOT", str(ROOT.parent)))
        scratch.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="workspace-test.", dir=scratch)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "mcr/main")
        (self.repo / "src").mkdir()
        (self.repo / "src/lib.rs").write_text("original\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("ignored/\nbazel-*\n", encoding="utf-8")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "initial")
        self.cache = self.root / "cache with spaces"
        self.lock = workspace.lock_path(self.repo, self.cache)
        self.fd = os.open(self.lock, os.O_RDWR)
        self.addCleanup(os.close, self.fd)
        self.environment = patch.dict(os.environ, RELEASE_WORKSPACE_LOCK_FD=str(self.fd),
                                      RELEASE_WORKSPACE_LOCK_FILE=str(self.lock))
        self.environment.start()
        self.addCleanup(self.environment.stop)
        workspace.check_lock(self.repo, self.cache)
        self.checkout = self.cache / "checkout"

    def git(self, root: Path, *args: str) -> bytes:
        return workspace.git(root, *args)

    def prepare(self, base: str = "mcr/main") -> Path:
        return workspace.prepare(self.repo, self.cache, base)

    def linked(self, name: str) -> Path:
        path = self.cache / name
        self.git(self.repo, "worktree", "add", "--detach", str(path), "mcr/main")
        return path

    def test_reset_reuses_directory_and_preserves_external_caches(self) -> None:
        self.prepare()
        inode = self.checkout.stat().st_ino
        source_head = self.git(self.repo, "rev-parse", "HEAD")
        (self.checkout / "src/lib.rs").write_text("patched\n", encoding="utf-8")
        (self.checkout / "stale.rs").write_text("stale\n", encoding="utf-8")
        ignored = self.checkout / "ignored"
        ignored.mkdir()
        (ignored / "old").write_text("discard\n", encoding="utf-8")
        nested = self.checkout / "nested"
        nested.mkdir()
        self.git(nested, "init", "-q")
        for name in ("target", "bazel"):
            directory = self.cache / name
            directory.mkdir()
            (directory / "keep").write_bytes(b"cached output")
        (self.checkout / "bazel-out").symlink_to(self.cache / "bazel", target_is_directory=True)
        self.prepare()
        self.assertEqual(self.checkout.stat().st_ino, inode)
        self.assertEqual((self.checkout / "src/lib.rs").read_text(encoding="utf-8"), "original\n")
        for name in ("stale.rs", "ignored", "nested", "bazel-out"):
            self.assertFalse(os.path.lexists(self.checkout / name), name)
        for name in ("target", "bazel"):
            self.assertEqual((self.cache / name / "keep").read_bytes(), b"cached output")
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), source_head)
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), b"")
        self.assertEqual(len(workspace.worktrees(self.repo)), 2)

    def test_adopts_newest_eligible_legacy_not_foreign_or_locked(self) -> None:
        older, newer = self.linked("checkout.aaaaaa"), self.linked("checkout.bbbbbb")
        locked = self.linked("checkout.cccccc")
        self.git(self.repo, "worktree", "lock", str(locked))
        (self.cache / "checkout.dddddd").symlink_to(self.repo, target_is_directory=True)
        foreign = self.cache / "checkout.eeeeee"
        self.git(self.repo, "clone", "-q", str(self.repo), str(foreign))
        os.utime(older, ns=(1_000_000_000, 1_000_000_000))
        os.utime(newer, ns=(2_000_000_000, 2_000_000_000))
        inode = newer.stat().st_ino
        self.checkout.mkdir()  # A pre-created empty directory must not hide legacy worktrees.
        self.prepare()
        self.assertEqual(self.checkout.stat().st_ino, inode)
        self.assertFalse(newer.exists())
        self.assertTrue(older.exists())
        self.assertTrue(locked.exists())
        self.assertTrue(foreign.exists())
        self.assertIn(self.checkout, workspace.worktrees(self.repo))
        self.assertNotIn(newer, workspace.worktrees(self.repo))

    def test_fixed_checkout_takes_precedence_and_legacy_ties_are_deterministic(self) -> None:
        first, second = self.linked("checkout.aaaaaa"), self.linked("checkout.bbbbbb")
        for path in (first, second):
            os.utime(path, ns=(1_000_000_000, 1_000_000_000))
        inode = second.stat().st_ino
        self.prepare()
        self.linked("checkout.zzzzzz")
        self.prepare()
        self.assertEqual(self.checkout.stat().st_ino, inode)

    def test_unchanged_content_and_mode_retain_mtime_but_changes_do_not(self) -> None:
        self.prepare()
        source = self.checkout / "src/lib.rs"
        added = self.checkout / "src/added.rs"
        source.write_text("patched\n", encoding="utf-8")
        added.write_text("added\n", encoding="utf-8")
        stamp = 1_234_567_890_123_456_789
        for path in (source, added):
            os.utime(path, ns=(stamp, stamp))
        self.prepare()
        source.write_text("patched\n", encoding="utf-8")
        added.write_text("added\n", encoding="utf-8")
        workspace.restore(self.repo, self.cache, finish=False)
        for path in (source, added):
            self.assertEqual(path.stat().st_mtime_ns, stamp)
        # Same-size content changes must not be mistaken for unchanged content.
        source.write_text("changed\n", encoding="utf-8")
        added.chmod(0o755)
        changed = source.stat().st_mtime_ns
        os.utime(added, ns=(stamp + 1000, stamp + 1000))
        workspace.restore(self.repo, self.cache, finish=True)
        self.assertEqual(source.stat().st_mtime_ns, changed)
        self.assertEqual(added.stat().st_mtime_ns, stamp + 1000)
        self.assertFalse((self.cache / ".checkout-mtimes.json").exists())

    def test_mtime_restore_does_not_follow_symlinks_or_hardlinks(self) -> None:
        self.prepare()
        source = self.checkout / "src/lib.rs"
        os.utime(source, ns=(100, 100))
        self.prepare()
        external = self.root / "external"
        external.mkdir()
        outside = external / "lib.rs"
        outside.write_bytes(source.read_bytes())
        stamp = outside.stat().st_mtime_ns
        shutil.rmtree(self.checkout / "src")
        (self.checkout / "src").symlink_to(external, target_is_directory=True)
        workspace.restore(self.repo, self.cache, finish=False)
        self.assertEqual(outside.stat().st_mtime_ns, stamp)
        (self.checkout / "src").unlink()
        (self.checkout / "src").mkdir()
        os.link(outside, source)
        workspace.restore(self.repo, self.cache, finish=True)
        self.assertEqual(outside.stat().st_mtime_ns, stamp)

    def test_changed_base_and_failed_ref_do_not_accumulate_patches(self) -> None:
        self.prepare()
        (self.repo / "src/lib.rs").write_text("next base\n", encoding="utf-8")
        self.git(self.repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qam", "next")
        (self.checkout / "src/lib.rs").write_text("old patch\n", encoding="utf-8")
        self.prepare()
        self.assertEqual((self.checkout / "src/lib.rs").read_text(encoding="utf-8"), "next base\n")
        (self.checkout / "src/lib.rs").write_text("retain on invalid ref\n", encoding="utf-8")
        with self.assertRaises(workspace.WorkspaceError):
            self.prepare("absent")
        self.assertEqual((self.checkout / "src/lib.rs").read_text(encoding="utf-8"), "retain on invalid ref\n")

    def test_empty_or_missing_checkout_can_be_created(self) -> None:
        self.checkout.mkdir()
        self.prepare()
        shutil.rmtree(self.checkout)
        # Recover only this absent worktree's registration, not unrelated ones.
        unrelated = self.linked("other-worktree")
        shutil.rmtree(unrelated)
        self.prepare()
        self.assertTrue((self.checkout / ".git").is_file())
        self.assertIn(unrelated, workspace.worktrees(self.repo))

    def test_refuses_unmanaged_or_symlink_fixed_path_without_deleting_it(self) -> None:
        self.checkout.mkdir()
        marker = self.checkout / "mine"
        marker.write_bytes(b"do not delete")
        with self.assertRaises(workspace.WorkspaceError):
            self.prepare()
        self.assertEqual(marker.read_bytes(), b"do not delete")
        shutil.rmtree(self.checkout)
        self.checkout.symlink_to(self.repo, target_is_directory=True)
        with self.assertRaises(workspace.WorkspaceError):
            self.prepare()
        self.assertEqual((self.repo / "src/lib.rs").read_text(encoding="utf-8"), "original\n")

    def test_refuses_attached_locked_and_index_locked_worktrees(self) -> None:
        self.prepare()
        self.git(self.checkout, "switch", "-qc", "do-not-reset")
        with self.assertRaises(workspace.WorkspaceError):
            self.prepare()
        self.git(self.checkout, "checkout", "--detach", "mcr/main")
        self.git(self.repo, "worktree", "lock", str(self.checkout))
        with self.assertRaises(workspace.WorkspaceError):
            self.prepare()
        self.git(self.repo, "worktree", "unlock", str(self.checkout))
        git_dir = Path(os.fsdecode(self.git(self.checkout, "rev-parse", "--absolute-git-dir").strip()))
        (git_dir / "index.lock").touch()
        with self.assertRaisesRegex(workspace.WorkspaceError, "index lock"):
            self.prepare()

    def test_refuses_foreign_repository_fixed_checkout(self) -> None:
        self.git(self.repo, "clone", "-q", str(self.repo), str(self.checkout))
        with self.assertRaises(workspace.WorkspaceError):
            self.prepare()
        self.assertTrue((self.checkout / ".git").is_dir())

    def test_rejects_unsafe_paths_and_lock_files(self) -> None:
        for path in (self.repo / "build-cache", Path("/tmp/codex-test")):
            with self.subTest(path=path), self.assertRaises(workspace.WorkspaceError):
                workspace.lock_path(self.repo, path)
        self.cache.chmod(0o777)
        with self.assertRaises(workspace.WorkspaceError):
            self.prepare()
        self.cache.chmod(0o700)
        (self.cache / "target").symlink_to(self.checkout / "target")
        with self.assertRaisesRegex(workspace.WorkspaceError, "compiler cache"):
            self.prepare()
        (self.cache / "target").unlink()
        self.lock.unlink()
        self.lock.symlink_to(self.repo / "src/lib.rs")
        with self.assertRaises(OSError):
            workspace.lock_path(self.repo, self.cache)
        self.assertEqual((self.repo / "src/lib.rs").read_text(encoding="utf-8"), "original\n")

    def test_requires_matching_lock_and_rejects_parallel_operation(self) -> None:
        other_fd = os.open(self.lock, os.O_RDWR)
        self.addCleanup(os.close, other_fd)
        with self.assertRaisesRegex(workspace.WorkspaceError, "another release operation"):
            workspace.check_lock(self.repo, self.cache, other_fd)
        wrong_fd = os.open(self.repo / "src/lib.rs", os.O_RDONLY)
        self.addCleanup(os.close, wrong_fd)
        with self.assertRaisesRegex(workspace.WorkspaceError, "does not match"):
            workspace.check_lock(self.repo, self.cache, wrong_fd)
        with patch.dict(os.environ, RELEASE_WORKSPACE_LOCK_FD=""):
            with self.assertRaisesRegex(workspace.WorkspaceError, "inherited checkout lock"):
                self.prepare()

    def test_run_closes_lock_for_tools_and_retains_it_in_waiter(self) -> None:
        # Use the actual common.sh launcher, not a model of descriptor handling.
        child = self.root / "command.py"
        ready = self.root / "ready"
        finish = self.root / "finish"
        child.write_text('''import os, pathlib, sys, time
assert 'RELEASE_WORKSPACE_LOCK_FD' not in os.environ
for fd in pathlib.Path('/proc/self/fd').iterdir():
    try:
        assert not os.readlink(fd).endswith('/.checkout.lock')
    except FileNotFoundError:
        pass
pathlib.Path(sys.argv[1]).touch()
while not pathlib.Path(sys.argv[2]).exists():
    time.sleep(0.01)
''', encoding="utf-8")
        other_cache = self.root / "command-cache"
        other_lock = workspace.lock_path(ROOT, other_cache)
        script = ('REPO_ROOT="$1"; source "$1/scripts/release/common.sh"; '
                  'acquire_release_workspace_lock "$6"; run "$2" -S "$3" "$4" "$5"')
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("RELEASE_WORKSPACE_LOCK_")}
        proc = subprocess.Popen(["bash", "-c", script, "test", str(ROOT), sys.executable,
                                 str(child), str(ready), str(finish), str(other_cache)],
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        observer = os.open(other_lock, os.O_RDWR)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(ready.exists())
            with self.assertRaises(BlockingIOError):
                fcntl.flock(observer, fcntl.LOCK_EX | fcntl.LOCK_NB)
            proc.kill()
            proc.wait(timeout=10)
            # Only the waiting shell can now hold this lock. The tool already
            # verified that none of its descriptors refer to the lock file.
            with self.assertRaises(BlockingIOError):
                fcntl.flock(observer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            finish.touch()
            if proc.poll() is None:
                proc.wait(timeout=10)
            if proc.stderr is not None:
                proc.stderr.close()
            deadline = time.monotonic() + 10
            while True:
                try:
                    fcntl.flock(observer, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        self.fail("checkout lock leaked after the command exited")
                    time.sleep(0.01)
            os.close(observer)



if __name__ == "__main__":
    unittest.main()
