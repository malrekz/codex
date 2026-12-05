#!/usr/bin/env python3
"""Regenerate the Rust-derived app-server schema bundles in a disposable checkout.

Both exporter invocations share the Cargo test binary and write to a staging
directory. Install only after both succeed, leaving identical inputs untouched.
Never generate into the author's checkout or edit generated fixtures by hand.
"""
from __future__ import annotations

import argparse
import filecmp
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_safety import ReleaseSafetyError, require_output_path, require_source_checkout

EXPORT_TEST = "schema_fixtures_tests::write_schema_fixtures_from_env"
GENERATED_ROOTS = ("json", "typescript", "precomputed")
PERSISTENT_FS_METHODS = {
    "fs/createFile": "FsCreateFile",
    "fs/readBoundedFile": "FsReadBoundedFile",
    "fs/ensureDirectory": "FsEnsureDirectory",
    "fs/removeFile": "FsRemoveFile",
    "fs/listBoundedDirectory": "FsListBoundedDirectory",
}
BUNDLES = tuple(
    Path("precomputed") / f"app-server-exports-{mode}.json.zst"
    for mode in ("stable", "experimental")
)
# Zstandard frame magic, not a substitute for the Rust fixture comparison.
ZSTD_MAGIC = bytes.fromhex("28 b5 2f fd")


def files_under(root: Path) -> dict[Path, Path]:
    """Inventory only regular, unlinked files; reject unsafe output trees."""
    if not os.path.lexists(root):
        return {}
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ReleaseSafetyError(f"generated schema root is not a directory: {root}")
    files: dict[Path, Path] = {}

    def onerror(error: OSError) -> None:
        raise error

    for directory, dirs, names in os.walk(root, followlinks=False, onerror=onerror):
        parent = Path(directory)
        for name in dirs:
            path = parent / name
            if not stat.S_ISDIR(path.lstat().st_mode):
                raise ReleaseSafetyError(f"invalid generated schema directory: {path}")
        for name in names:
            path = parent / name
            entry = path.lstat()
            if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                raise ReleaseSafetyError(f"invalid generated schema file: {path}")
            files[path.relative_to(root)] = path
    return files


def inventory(root: Path) -> dict[Path, Path]:
    return {
        Path(name) / relative: source
        for name in GENERATED_ROOTS
        for relative, source in files_under(root / name).items()
    }


def contains_method(value: object, method: str) -> bool:
    if isinstance(value, dict):
        return any(contains_method(item, method) for item in value.values())
    if isinstance(value, list):
        return any(contains_method(item, method) for item in value)
    return value == method


def validate_generated(files: dict[Path, Path]) -> None:
    json_request = Path("json/ClientRequest.json")
    ts_request = Path("typescript/ClientRequest.ts")
    required = {json_request, ts_request, *BUNDLES}
    for type_name in PERSISTENT_FS_METHODS.values():
        for suffix in ("Params", "Response"):
            required.add(Path(f"json/v2/{type_name}{suffix}.json"))
            required.add(Path(f"typescript/v2/{type_name}{suffix}.ts"))
    for relative in sorted(required):
        if relative not in files or files[relative].stat().st_size == 0:
            raise ValueError(f"missing generated app-server schema artifact: {relative}")
    request = json.loads(files[json_request].read_text(encoding="utf-8"))
    typescript = files[ts_request].read_text(encoding="utf-8")
    for method in PERSISTENT_FS_METHODS:
        if not contains_method(request, method):
            raise ValueError(f"generated JSON request schema omits {method}")
        if f'"{method}"' not in typescript and f"'{method}'" not in typescript:
            raise ValueError(f"generated TypeScript request schema omits {method}")
    for relative in BUNDLES:
        with files[relative].open("rb") as stream:
            if stream.read(len(ZSTD_MAGIC)) != ZSTD_MAGIC:
                raise ValueError(f"invalid generated compressed schema bundle: {relative}")


def install_generated(stage: Path, destination: Path) -> int:
    generated = inventory(stage)
    validate_generated(generated)
    existing = inventory(destination)
    changed = 0
    # The stage is a sibling of the destination. Atomic replacement of each
    # changed file avoids copying large compressed bundles or partial writes.
    # Consumers start only after this function returns successfully.
    for relative, source in sorted(generated.items()):
        target = destination / relative
        previous = existing.get(relative)
        if previous is not None and filecmp.cmp(source, previous, shallow=False):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        changed += 1
    # Remove obsolete generated files only after all fresh output is present.
    for relative in sorted(existing.keys() - generated.keys()):
        existing[relative].unlink()
        changed += 1
    return changed


def refresh(repo: Path, target: str, toolchain: str | None, jobs: int = 2) -> int:
    if jobs < 1:
        raise ValueError("schema compiler job count must be positive")
    repo = require_source_checkout(repo, detached_only=True)
    schema = require_output_path(repo / "codex-rs/app-server-protocol/schema", allow_detached=True)
    # Fail before invoking Cargo if the existing tree is unsafe.
    inventory(schema)
    command = [
        sys.executable, "-B", str(repo / "scripts/release/rust_toolchain.py"),
        "--repo-root", str(repo),
    ]
    if toolchain:
        command.extend(("--toolchain", toolchain))
    command.extend((
        "--", "cargo", "test", "--lib",
        "--manifest-path", str(repo / "codex-rs/Cargo.toml"),
        "--target", target, "--jobs", str(jobs), "-p", "codex-app-server-protocol",
        "--", "--exact", "--ignored", EXPORT_TEST,
    ))
    with tempfile.TemporaryDirectory(prefix=".release-schema-", dir=schema.parent) as temporary:
        stage = Path(temporary)
        env = dict(os.environ)
        # Do not let an ambient formatter run or rewrite unrelated paths.
        env.pop("CODEX_APP_SERVER_SCHEMA_PRETTIER", None)
        env.update(CODEX_APP_SERVER_SCHEMA_ROOT=str(stage), RUST_MIN_STACK="8388608")
        for mode in ("0", "1"):
            env["CODEX_APP_SERVER_SCHEMA_EXPERIMENTAL"] = mode
            subprocess.run(command, cwd=repo, env=env, check=True)
        return install_generated(stage, schema)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--toolchain")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    try:
        changed = refresh(args.repo_root, args.target, args.toolchain, args.jobs)
    except subprocess.CalledProcessError as error:
        print(f"app-server schema exporter failed: {error}", file=sys.stderr)
        return error.returncode if error.returncode > 0 else 128 - error.returncode
    except (OSError, ValueError) as error:
        print(f"app-server schema refresh failed: {error}", file=sys.stderr)
        return 1
    print(f"Regenerated stable and experimental app-server schemas ({changed} changed files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
