#!/usr/bin/env python3
"""Enforce release write boundaries without changing Git or filesystem state.

Attached source checkouts may be written only on the authored branch, and only
inside the protected overlay. Source generation/compilation belongs in a detached
linked worktree. External scratch directories must not overlap any Git worktree.
Every destination is inspected separately from the repository supplying inputs.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import stat
import subprocess
import sys

# Direct invocations must not leave __pycache__ in a mirror checkout.
sys.dont_write_bytecode = True

AUTHORING_REF = "refs/heads/mcr/main"
PROTECTED_ROOTS = (
    ".mcr", "debian", "scripts/release", "patches/release", ".github", ".circleci",
    ".devcontainer", ".vscode", ".codex", ".agents", "bazel",
)
PROTECTED_FILES = (
    "AGENTS.md", "AGENTS.override.md", ".gitlab-ci.yml", "Makefile", ".cirrus.yml",
    ".bazelversion", ".bazelignore", ".bazelrc", "justfile",
)
GIT_SELECTORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_NAMESPACE")


class ReleaseSafetyError(ValueError):
    """A release command would write outside its allowed checkout or paths."""


def git_environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    return env


def _git(root: Path, *args: str) -> bytes:
    result = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(root), *args],
        env=git_environment(), capture_output=True, check=False, timeout=30,
    )
    if result.returncode:
        raise ReleaseSafetyError(
            f"cannot inspect release worktree {root}: "
            + result.stderr.decode("utf-8", errors="replace").strip()
        )
    return result.stdout.rstrip(b"\n")


def _absolute(path: Path) -> Path:
    if ".." in path.parts:
        raise ReleaseSafetyError(f"release write path contains traversal: {path}")
    return Path(os.path.abspath(path))


def _no_symlinks(path: Path) -> None:
    for component in (*reversed(path.parents), path):
        try:
            entry = component.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(entry.st_mode):
            raise ReleaseSafetyError(f"release write path contains a symlink: {component}")
        if component != path and not stat.S_ISDIR(entry.st_mode):
            raise ReleaseSafetyError(f"release write parent is not a directory: {component}")
        if component == path and stat.S_ISREG(entry.st_mode) and entry.st_nlink != 1:
            raise ReleaseSafetyError(f"release write destination has multiple hard links: {component}")


def containing_worktree(path: Path) -> Path | None:
    """Locate even an unborn or damaged worktree; invalid Git metadata fails closed."""
    path = _absolute(path)
    for candidate in (path, *path.parents):
        if os.path.lexists(candidate / ".git"):
            actual = Path(os.fsdecode(_git(candidate, "rev-parse", "--show-toplevel"))).resolve()
            if actual != candidate.resolve():
                raise ReleaseSafetyError(f"Git worktree root does not match {candidate}")
            return candidate
    return None


def _branch(root: Path, *, allow_detached: bool = False, detached_only: bool = False) -> None:
    head = _git(root, "rev-parse", "--symbolic-full-name", "HEAD")
    if head == AUTHORING_REF.encode() and not detached_only:
        return
    if head == b"HEAD" and (allow_detached or detached_only) and (root / ".git").is_file():
        # A detached primary checkout is not a disposable linked build tree.
        _git(root, "rev-parse", "--verify", "HEAD^{commit}")
        return
    label = os.fsdecode(head)
    raise ReleaseSafetyError(
        f"refusing release writes in {root} on {label}; "
        + ("a detached linked build worktree is required" if detached_only else
           f"the authored checkout must be on {AUTHORING_REF}")
    )


def require_source_checkout(root: Path, *, allow_detached: bool = False,
                            detached_only: bool = False) -> Path:
    for key in GIT_SELECTORS:
        if os.environ.get(key):
            raise ReleaseSafetyError(f"unset {key} before running a release writer")
    root = _absolute(root)
    _no_symlinks(root)
    if containing_worktree(root) != root:
        raise ReleaseSafetyError(f"release source must be a Git worktree root: {root}")
    _branch(root, allow_detached=allow_detached, detached_only=detached_only)
    return root


def require_output_path(path: Path, *, allow_detached: bool = False,
                        external: bool = False) -> Path:
    path = _absolute(path)
    _no_symlinks(path)
    root = containing_worktree(path)
    if root is not None:
        if external:
            raise ReleaseSafetyError(f"release cache/artifacts must be outside Git worktrees: {path}")
        relative = path.relative_to(root).as_posix()
        if relative == ".mcr/COMPLETED" or relative.startswith(".mcr/COMPLETED/"):
            allow_detached = False
        _branch(root, allow_detached=allow_detached)
        if _git(root, "rev-parse", "--symbolic-full-name", "HEAD") != b"HEAD":
            if relative not in PROTECTED_FILES and not any(
                relative == owned or relative.startswith(owned + "/") for owned in PROTECTED_ROOTS
            ):
                raise ReleaseSafetyError(f"release write is outside protected overlay paths: {path}")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("source", "output", "external"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--allow-detached", action="store_true")
    parser.add_argument("--detached-only", action="store_true")
    args = parser.parse_args()
    try:
        if args.operation == "source":
            require_source_checkout(args.path, allow_detached=args.allow_detached,
                                    detached_only=args.detached_only)
        else:
            require_output_path(args.path, allow_detached=args.allow_detached,
                                external=args.operation == "external")
    except (ReleaseSafetyError, OSError, subprocess.TimeoutExpired) as error:
        print(f"ERROR: release write guard: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
