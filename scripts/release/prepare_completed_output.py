#!/usr/bin/env python3
"""Safely reset the active repository's completed release output.

The release build reads instruction sources from the reconciled checkout but
publishes the completed export in the repository that invoked ``make``.  This
helper owns the two operations that happen outside the exporter itself:
removing stale ``.mcr/COMPLETED`` output and copying the final generated
``config.schema.json`` into that directory.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_safety import ReleaseSafetyError, require_output_path, require_source_checkout


MAX_SCHEMA_BYTES = 8 * 1024 * 1024
_READ_CHUNK = 1024 * 1024


class CompletedOutputError(ValueError):
    """Raised when a completed-output path or source is unsafe."""


def _fail(message: str) -> "NoReturn":
    raise CompletedOutputError(message)


def _ensure_no_symlink_components(path: Path, *, allow_missing_leaf: bool = False) -> None:
    if not path.is_absolute():
        _fail(f"path must be absolute: {path}")
    current = Path(path.anchor)
    for index, part in enumerate(path.parts[1:]):
        current /= part
        try:
            entry = current.lstat()
        except FileNotFoundError:
            if allow_missing_leaf and index == len(path.parts[1:]) - 1:
                return
            continue
        if stat.S_ISLNK(entry.st_mode):
            _fail(f"symlink path component is not allowed: {current}")


def _validate_paths(repo_root: Path, completed_dir: Path) -> tuple[Path, Path]:
    repo_root = repo_root.absolute()
    completed_dir = completed_dir.absolute()
    if not repo_root.is_dir() or repo_root.is_symlink():
        _fail(f"repository root must be a non-symlink directory: {repo_root}")
    _ensure_no_symlink_components(repo_root)
    expected = repo_root / ".mcr" / "COMPLETED"
    if completed_dir != expected:
        _fail(f"completed directory must be exactly {expected}, got {completed_dir}")
    _ensure_no_symlink_components(repo_root / ".mcr", allow_missing_leaf=True)
    if completed_dir.is_symlink():
        _fail(f"completed directory must not be a symlink: {completed_dir}")
    if completed_dir.exists() and not completed_dir.is_dir():
        _fail(f"completed output is not a directory: {completed_dir}")
    try:
        require_source_checkout(repo_root)
        require_output_path(completed_dir)
    except ReleaseSafetyError as error:
        _fail(str(error))
    return repo_root, completed_dir


def _fsync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def reset_completed(repo_root: Path, completed_dir: Path) -> None:
    _, completed_dir = _validate_paths(repo_root, completed_dir)
    parent = completed_dir.parent
    _ensure_no_symlink_components(parent, allow_missing_leaf=True)
    parent.mkdir(parents=True, exist_ok=True)
    _ensure_no_symlink_components(parent)
    if completed_dir.exists():
        shutil.rmtree(completed_dir)
    completed_dir.mkdir(mode=0o755)
    _ensure_no_symlink_components(completed_dir)
    _fsync_directory(parent)


def _read_schema(path: Path) -> tuple[int, bytes]:
    if not path.is_absolute():
        _fail(f"schema source must be absolute: {path}")
    _ensure_no_symlink_components(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        _fail(f"cannot open schema source {path}: {error}")
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            _fail(f"schema source is not a single-link regular file: {path}")
        if before.st_size > MAX_SCHEMA_BYTES:
            _fail(f"schema source exceeds {MAX_SCHEMA_BYTES} bytes: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, _READ_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_SCHEMA_BYTES:
                _fail(f"schema source grew beyond {MAX_SCHEMA_BYTES} bytes: {path}")
            chunks.append(chunk)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (before.st_dev, before.st_ino, total):
            _fail(f"schema source changed while it was read: {path}")
        return stat.S_IMODE(after.st_mode), b"".join(chunks)
    finally:
        os.close(fd)


def copy_schema(repo_root: Path, completed_dir: Path, schema_source: Path) -> None:
    _, completed_dir = _validate_paths(repo_root, completed_dir)
    if schema_source.name != "config.schema.json":
        _fail(f"schema source must be named config.schema.json: {schema_source}")
    mode, data = _read_schema(schema_source.absolute())
    if not completed_dir.is_dir() or completed_dir.is_symlink():
        _fail(f"completed directory is missing or unsafe: {completed_dir}")
    destination = completed_dir / "config.schema.json"
    _ensure_no_symlink_components(destination.parent)
    temporary_fd, temporary_name = tempfile.mkstemp(prefix=".config.schema.json.tmp-", dir=completed_dir)
    temporary = Path(temporary_name)
    try:
        view = memoryview(data)
        while view:
            written = os.write(temporary_fd, view)
            if written <= 0:
                _fail(f"short write while creating {temporary}")
            view = view[written:]
        os.fsync(temporary_fd)
        os.close(temporary_fd)
        temporary_fd = -1
        os.chmod(temporary, mode & 0o777, follow_symlinks=False)
        os.replace(temporary, destination)
        _fsync_directory(completed_dir)
    except BaseException:
        if temporary_fd >= 0:
            os.close(temporary_fd)
        if temporary.exists() or temporary.is_symlink():
            temporary.unlink()
        raise


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("reset", "copy-schema"))
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--completed-dir", type=Path, required=True)
    parser.add_argument("--schema-source", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.operation == "reset":
            if args.schema_source is not None:
                _fail("--schema-source is only valid with copy-schema")
            reset_completed(args.repo_root, args.completed_dir)
            print(f"ok: reset completed output at {args.completed_dir}")
            return 0
        if args.schema_source is None:
            _fail("copy-schema requires --schema-source")
        copy_schema(args.repo_root, args.completed_dir, args.schema_source)
        print(f"ok: copied config.schema.json to {args.completed_dir}")
        return 0
    except (CompletedOutputError, OSError) as error:
        print(f"error: completed output preparation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
