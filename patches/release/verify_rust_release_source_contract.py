#!/usr/bin/env python3
"""Validate source-level Rust release guards after applying the patch queue."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


RELEASE_BINARY_RECURSION_LIMIT = '#![recursion_limit = "256"]'
# Library crate attributes do not cover the separate binary crate roots.
RECURSION_LIMIT_BINARIES = ("cli", "exec", "tui", "app-server")
DEBUG_ONLY_HTTP_IMPORTS = (
    "HttpClientFactory",
    "OutboundProxyPolicy",
)
INSTRUCTION_OVERRIDE_RUNTIME_ROOTS = (
    Path("codex-rs/app-server/src"),
    Path("codex-rs/core/src"),
    Path("codex-rs/models-manager/src"),
    Path("codex-rs/tui/src"),
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Validate Rust source contracts that must hold in the reconciled "
            "release worktree before compilation."
        ),
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        required=True,
        help="Reconciled repository root containing the applied patch queue.",
    )
    return parser.parse_args()


def read_text(path: Path, errors: list[str]) -> str:
    if not path.is_file():
        errors.append(f"missing source file: {path}")
        return ""
    return path.read_text(encoding="utf-8")


def verify_release_binary_recursion_limits(repo_root: Path, errors: list[str]) -> None:
    for crate in RECURSION_LIMIT_BINARIES:
        path = repo_root / "codex-rs" / crate / "src" / "main.rs"
        text = read_text(path, errors)
        if not text.startswith(f"{RELEASE_BINARY_RECURSION_LIMIT}\n"):
            errors.append(
                f"codex {crate} binary crate root must start with "
                f"{RELEASE_BINARY_RECURSION_LIMIT}: {path}"
            )


def verify_atomic_update_api(repo_root: Path, errors: list[str]) -> None:
    path = (
        repo_root
        / "codex-rs"
        / "code-mode-runtime"
        / "src"
        / "session_runtime"
        / "mod.rs"
    )
    text = read_text(path, errors)
    if not text:
        return
    match = re.search(
        r"fn allocate_cell_id\(&self\).*?(?=\n    async fn start_cell)",
        text,
        flags=re.DOTALL,
    )
    if match is None:
        errors.append(f"missing SessionRuntime::allocate_cell_id implementation: {path}")
        return
    body = match.group(0)
    if ".fetch_update(" in body:
        errors.append(f"deprecated AtomicU64::fetch_update remains in {path}")
    if ".try_update(" not in body:
        errors.append(f"AtomicU64::try_update is missing from {path}")


def verify_debug_only_http_imports(repo_root: Path, errors: list[str]) -> None:
    path = repo_root / "codex-rs" / "cloud-tasks" / "src" / "lib.rs"
    text = read_text(path, errors)
    if not text:
        return
    for import_name in DEBUG_ONLY_HTTP_IMPORTS:
        pattern = re.compile(
            rf"(?m)^#\[cfg\(debug_assertions\)\]\n"
            rf"use codex_http_client::{import_name};$"
        )
        if pattern.search(text) is None:
            errors.append(
                "release-only unused import guard is missing for "
                f"codex_http_client::{import_name}: {path}"
            )


def verify_instruction_override_wiring(repo_root: Path, errors: list[str]) -> tuple[int, int]:
    inventory = json.loads(read_text(repo_root / "scripts/release/instruction_inventory.json", errors))
    typed_path = repo_root / "codex-rs/config/src/instruction_overrides.rs"
    typed = read_text(typed_path, errors)
    keys = set(re.findall(r'paths\.push\(\("([^"{}]+)"\.to_owned\(\)', typed))
    bindings = {".".join(binding["path"][1:]) for asset in inventory["override_assets"]
                for binding in asset.get("config_bindings", [])}
    for key in sorted(keys ^ bindings):
        errors.append(f"typed loader/inventory key mismatch: {key}")
    runtime_sources = []
    for path in (repo_root / "codex-rs").rglob("*.rs"):
        if "tests" in path.parts or path.name.endswith(("_tests.rs", "tests.rs")) or path == typed_path:
            continue
        if path == repo_root / "codex-rs/core/src/config/instruction_overrides.rs":
            continue  # Validation isn't consumption.
        runtime_sources.append(path.read_text(encoding="utf-8"))
    runtime = "\n".join(runtime_sources)
    for key in sorted(bindings):
        if f'"{key}"' not in runtime:
            errors.append(f"configured key has no production consumer: {key}")
    registry = read_text(repo_root / "codex-rs/core/src/tools/registry.rs", errors)
    trait_start = registry.find("pub(crate) trait CoreToolRuntime")
    trait_end = registry.find("\n}\n\npub(super) fn", trait_start)
    contract = registry[trait_start:trait_end] if trait_start >= 0 and trait_end > trait_start else ""
    methods = set(re.findall(r'\bfn ([a-z_]+)', contract))
    adapter = read_text(repo_root / "codex-rs/core/src/tools/instruction_overrides.rs", errors)
    for method in sorted(methods):
        if not re.search(rf'\bfn {method}\b', adapter):
            errors.append(f"tool adapter does not preserve new CoreToolRuntime method: {method}")
    for path in (repo_root / "codex-rs/state").rglob("*.sql"):
        if "memory_hardening" not in str(path):
            continue
        if not path.read_text(encoding="utf-8").strip():
            errors.append(f"empty memory SQL: {path}")
    return len(bindings), len(methods)


def verify_migration_history(repo_root: Path, errors: list[str]) -> None:
    baseline = json.loads(read_text(repo_root / "scripts/release/migration_baseline.json", errors))["sha256"]
    for relative, expected in baseline.items():
        path = repo_root / relative
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            errors.append(f"historical migration was changed or removed: {relative}")
    state = repo_root / "codex-rs/state"
    for directory in sorted(state.iterdir()):
        if not directory.is_dir() or not directory.name.endswith("migrations"):
            continue
        seen = {}
        for path in sorted(directory.glob("*.sql")):
            prefix = path.name.split("_", 1)[0]
            if not prefix.isdecimal():
                errors.append(f"invalid migration version: {path}")
                continue
            version = int(prefix)
            if version in seen:
                errors.append(f"duplicate migration version in {directory.name}: {path.name}, {seen[version]}")
            seen[version] = path.name


def main() -> int:
    args = parse_args()
    repo_root = args.repo_root.resolve()
    errors: list[str] = []

    verify_migration_history(repo_root, errors)
    verify_release_binary_recursion_limits(repo_root, errors)
    verify_atomic_update_api(repo_root, errors)
    verify_debug_only_http_imports(repo_root, errors)
    override_binding_count, override_field_count = verify_instruction_override_wiring(
        repo_root,
        errors,
    )

    if errors:
        print("error: Rust release source contract validation failed", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1

    print(
        "ok: Rust release source contracts verified "
        f"({override_binding_count} instruction bindings, "
        f"{override_field_count} preserved runtime methods)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
