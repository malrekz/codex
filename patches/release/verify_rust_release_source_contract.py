#!/usr/bin/env python3
"""Validate source-level Rust release guards after applying the patch queue."""

import argparse
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path


RELEASE_BINARY_RECURSION_LIMIT = '#![recursion_limit = "256"]'
# Library crate attributes do not cover the separate binary crate roots.
RECURSION_LIMIT_BINARIES = ("cli", "exec", "tui", "app-server")
# Library crate roots are checked independently by rustc.
RECURSION_LIMIT_LIBRARIES = {
    "core": 512,
    "memories/write": 256,
    "ext/mcp": 256,
    "app-server": 512,
    "ext/queue": 256,
    "ext/guardian-v2": 256,
    "agent-message-board-host": 256,
    "exec": 512,
    "exec-server-cli": 256,
    "tui": 512,
}
MEMORY_WRITE_MANIFEST = Path("codex-rs/memories/write/Cargo.toml")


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


def verify_release_library_recursion_limits(repo_root: Path, errors: list[str]) -> None:
    for crate, minimum in RECURSION_LIMIT_LIBRARIES.items():
        path = repo_root / "codex-rs" / crate / "src" / "lib.rs"
        text = read_text(path, errors)
        limits = re.findall(r'(?m)^#!\[recursion_limit\s*=\s*"([0-9]+)"\]$', text)
        if len(limits) != 1 or int(limits[0]) < minimum:
            errors.append(
                f"codex {crate} library must declare exactly one recursion_limit "
                f"of at least {minimum}: {path}"
            )


def verify_saved_prompt_module_boundaries(repo_root: Path, errors: list[str]) -> None:
    """Catch the specific truncated-file regression before invoking Cargo.

    This is a cheap source-integrity check, not a Rust parser. Cargo remains
    responsible for complete syntax, type and ownership validation.
    """
    for relative in (
        "codex-rs/tui/src/chatwidget/prompt_menu.rs",
        "codex-rs/tui/src/prompt_files.rs",
    ):
        path = repo_root / relative
        error_count = len(errors)
        text = read_text(path, errors)
        if len(errors) != error_count:
            continue
        lines = text.rstrip().splitlines()
        if not lines or lines[-1] != "}":
            errors.append(f"saved prompt module is missing its final top-level delimiter: {path}")
            continue
        if path.name == "prompt_menu.rs" and "\n}\n\nfn project_prompt_selection_action(" not in text:
            errors.append(f"saved prompt menu impl is not closed before the selection helper: {path}")


def verify_memory_write_io_features(repo_root: Path, errors: list[str]) -> None:
    path = repo_root / MEMORY_WRITE_MANIFEST
    text = read_text(path, errors)
    if not text:
        return
    try:
        manifest = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        errors.append(f"invalid memory-write manifest: {path}: {error}")
        return
    dependencies = manifest.get("dependencies", {})
    tokio = dependencies.get("tokio", {})
    if not isinstance(tokio, dict) or not {"fs", "io-util"} <= set(tokio.get("features", [])):
        errors.append(f"memory-write must directly enable Tokio fs and io-util: {path}")


def find_missing_runtime_keys(repo_root: Path, typed_path: Path, bindings: set[str]) -> set[str]:
    missing = set(bindings)
    if not missing:
        return missing
    key_pattern = re.compile(r'"(' + "|".join(re.escape(key) for key in sorted(bindings)) + r')"')
    for path in (repo_root / "codex-rs").rglob("*.rs"):
        if "tests" in path.parts or path.name.endswith(("_tests.rs", "tests.rs")) or path == typed_path:
            continue
        if path == repo_root / "codex-rs/core/src/config/instruction_overrides.rs":
            continue  # Validation isn't consumption.
        missing.difference_update(key_pattern.findall(path.read_text(encoding="utf-8")))
        if not missing:
            break
    return missing


def core_tool_runtime_methods(registry: str, errors: list[str]) -> set[str]:
    trait_start = registry.find("pub(crate) trait CoreToolRuntime")
    trait_end = registry.find("\n}", trait_start)
    if trait_start < 0 or trait_end <= trait_start:
        errors.append("missing CoreToolRuntime trait contract")
        return set()
    methods = set(re.findall(r'\bfn ([a-z_]+)', registry[trait_start:trait_end]))
    if not methods:
        errors.append("CoreToolRuntime trait contract has no methods")
    return methods


def core_tool_runtime_signature(source: str, method: str) -> tuple[tuple[str, ...], str] | None:
    """Compare the two simple, non-generic signatures that recently drifted.

    Ignore parameter names, formatting and trailing commas. Unsupported syntax
    fails closed so a future API change requires review rather than a false pass.
    Rust compilation remains the authoritative type check.
    """
    matches = list(re.finditer(
        rf"\bfn\s+{re.escape(method)}\s*\(([^()]*)\)\s*->\s*([^{{}};]+?)\s*(?:\{{|;)",
        source,
    ))
    if len(matches) != 1:
        return None
    parameters, result = matches[0].groups()
    types = []
    for parameter in parameters.split(","):
        parameter = parameter.strip()
        if not parameter:
            continue
        _, separator, annotation = parameter.partition(":")
        types.append(re.sub(r"\s+", "", annotation if separator else parameter))
    return tuple(types), re.sub(r"\s+", "", result)


def verify_core_tool_runtime_adapter_signatures(
    registry: str, adapter: str, errors: list[str]
) -> None:
    trait_start = registry.find("pub(crate) trait CoreToolRuntime")
    trait_end = registry.find("\n}", trait_start)
    impl_start = adapter.find("impl CoreToolRuntime for InstructionOverrideRuntime")
    impl_end = adapter.find("\n}", impl_start)
    if trait_start < 0 or trait_end <= trait_start or impl_start < 0 or impl_end <= impl_start:
        errors.append("missing CoreToolRuntime trait or instruction adapter implementation")
        return
    trait = registry[trait_start:trait_end]
    implementation = adapter[impl_start:impl_end]
    for method in ("cached_code_mode_definitions", "with_updated_hook_input"):
        expected = core_tool_runtime_signature(trait, method)
        actual = core_tool_runtime_signature(implementation, method)
        if expected is None or actual != expected:
            errors.append(
                f"CoreToolRuntime adapter signature mismatch for {method}: "
                f"expected {expected!r}, found {actual!r}"
            )


def verify_sampling_admission_preemption(turn: str, errors: list[str]) -> None:
    """Admission preemption is a follow-up, never an explicit worker self-stop."""
    results = re.findall(
        r"admission_preempted\.load\(Ordering::Relaxed\)\s*"
        r"&&\s*!cancellation_token\.is_cancelled\(\)\s*(?:=>\s*)?"
        r"\{\s*(?:return|break)\s+Ok\(\s*SamplingRequestResult\s*\{([^{}]*)\}",
        turn,
    )
    if len(results) != 2:
        errors.append(
            f"expected two sampling admission preemption result initializers, found {len(results)}"
        )
        return
    for index, fields in enumerate(results, start=1):
        for name, value in (("needs_follow_up", "true"), ("worker_self_stop", "false")):
            if not re.search(rf"\b{name}\s*:\s*{value}\s*,", fields):
                errors.append(f"sampling admission preemption path {index} must set {name}: {value}")


def verify_instruction_override_wiring(repo_root: Path, errors: list[str]) -> tuple[int, int]:
    inventory = json.loads(read_text(repo_root / "scripts/release/instruction_inventory.json", errors))
    typed_path = repo_root / "codex-rs/config/src/instruction_overrides.rs"
    typed = read_text(typed_path, errors)
    keys = set(re.findall(r'paths\.push\(\("([^"{}]+)"\.to_owned\(\)', typed))
    bindings = {".".join(binding["path"][1:]) for asset in inventory["override_assets"]
                for binding in asset.get("config_bindings", [])}
    for key in sorted(keys ^ bindings):
        errors.append(f"typed loader/inventory key mismatch: {key}")
    for key in sorted(find_missing_runtime_keys(repo_root, typed_path, bindings)):
        errors.append(f"configured key has no production consumer: {key}")
    registry = read_text(repo_root / "codex-rs/core/src/tools/registry.rs", errors)
    methods = core_tool_runtime_methods(registry, errors)
    adapter = read_text(repo_root / "codex-rs/core/src/tools/instruction_overrides.rs", errors)
    for method in sorted(methods):
        if not re.search(rf'\bfn {method}\b', adapter):
            errors.append(f"tool adapter does not preserve new CoreToolRuntime method: {method}")
    verify_core_tool_runtime_adapter_signatures(registry, adapter, errors)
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
    verify_release_library_recursion_limits(repo_root, errors)
    verify_saved_prompt_module_boundaries(repo_root, errors)
    verify_memory_write_io_features(repo_root, errors)
    verify_sampling_admission_preemption(
        read_text(repo_root / "codex-rs/core/src/session/turn.rs", errors),
        errors,
    )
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
