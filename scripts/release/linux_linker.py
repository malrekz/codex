#!/usr/bin/env python3
"""Select an installed GNU/Linux linker without modifying host configuration.

Cargo uses Clang as its driver and exactly one ELF linker: mold, LLD, or the
system default. Bazel retains its separate hermetic LLVM toolchain. No linker
plugin LTO, LD_PRELOAD interception, registry writes, or downloads are used.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_safety import require_output_path

TARGET = "x86_64-unknown-linux-gnu"
TARGET_KEY = "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU"
SEPARATOR = "\x1f"
# Only these assignments are exported to a parent release shell; no credentials.
BUILD_ENV_KEYS = (
    "CARGO_ENCODED_RUSTFLAGS", f"{TARGET_KEY}_LINKER",
    "RELEASE_TARGET_CPU", "RELEASE_LINKER", "RELEASE_CLANG", "RELEASE_LINKER_PATH",
    "RELEASE_LINKER_CONFIG",
)


class LinkerError(ValueError):
    """Missing/invalid explicitly selected tools or conflicting raw flags."""


def safe_search_path(env: dict[str, str]) -> str:
    # An empty or relative PATH component must not make the worktree a tool root.
    return os.pathsep.join(
        entry for entry in env.get("PATH", os.defpath).split(os.pathsep)
        if os.path.isabs(entry)
    )


def executable(path: str, description: str) -> str:
    candidate = Path(path)
    if not candidate.is_absolute() or not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise LinkerError(f"{description} must name an existing absolute executable: {path!r}")
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise LinkerError(f"{description} contains control characters")
    # Do not resolve symlinks: ld.lld/clang++ can select their mode by argv[0].
    return os.path.abspath(candidate)


def find_tool(name: str, env: dict[str, str], *, versioned: bool = False) -> str | None:
    path = safe_search_path(env)
    if not path:
        return None
    found = shutil.which(name, path=path)
    if found:
        return executable(found, name)
    if versioned:
        # Respect PATH directory priority, then choose the highest numeric suffix.
        # This supports Debian's clang-N/ld.lld-N without a hard-coded LLVM version.
        pattern = re.compile(re.escape(name) + r"-([0-9]+)$")
        for directory in path.split(os.pathsep):
            if not directory:
                continue
            try:
                matches = [(int(match[1]), entry) for entry in Path(directory).iterdir()
                           if (match := pattern.fullmatch(entry.name))
                           and entry.is_file() and os.access(entry, os.X_OK)]
            except OSError:
                continue
            if matches:
                return executable(str(max(matches)[1]), name)
    return None


def run_output(command: list[str], env: dict[str, str], *, timeout: int = 30) -> str:
    try:
        result = subprocess.run(command, env=env, capture_output=True,
                                encoding="utf-8", errors="backslashreplace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LinkerError(f"cannot run {command[0]}: {error}") from error
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or "no diagnostic output"
        raise LinkerError(f"{command[0]} failed ({result.returncode}): {detail}")
    return result.stdout.strip()


def select_linker(env: dict[str, str]) -> dict[str, str | None]:
    requested = env.get("RELEASE_LINKER", "auto")
    if requested not in {"auto", "mold", "lld", "system"}:
        raise LinkerError("RELEASE_LINKER must be auto, mold, lld, or system")
    override = env.get("RELEASE_LINKER_PATH", "")
    if override and requested not in {"mold", "lld"}:
        raise LinkerError("RELEASE_LINKER_PATH requires RELEASE_LINKER=mold or lld")
    clang_override = env.get("RELEASE_CLANG", "")
    clang = (executable(clang_override, "RELEASE_CLANG") if clang_override
             else find_tool("clang", env, versioned=True))
    if clang is None and requested in {"mold", "lld"}:
        raise LinkerError(f"{requested} requires an installed Clang driver; set RELEASE_CLANG")
    driver = clang or find_tool("cc", env) or find_tool("gcc", env)
    if driver is None:
        raise LinkerError("no installed Clang or system C linker driver found")
    driver_lines = run_output([driver, "--version"], env).splitlines()
    if not driver_lines:
        raise LinkerError(f"selected driver returned an empty version: {driver}")
    driver_version = driver_lines[0]
    if clang and "clang" not in driver_version.lower():
        raise LinkerError(f"selected Clang driver has an unexpected version: {driver_version!r}")

    backend = requested
    linker = None
    if clang and requested in {"auto", "mold"}:
        linker = executable(override, "RELEASE_LINKER_PATH") if override else find_tool("mold", env)
        if linker:
            backend = "mold"
    if clang and (requested == "lld" or (requested == "auto" and linker is None)):
        if override:
            linker = executable(override, "RELEASE_LINKER_PATH")
        else:
            sibling = Path(clang).parent / "ld.lld"
            linker = (str(sibling) if sibling.is_file() and os.access(sibling, os.X_OK)
                      else find_tool("ld.lld", env, versioned=True))
        if linker:
            backend = "lld"
    if requested in {"mold", "lld"} and linker is None:
        raise LinkerError(f"requested {requested} is not installed; no silent fallback is allowed")
    if requested == "auto" and linker is None:
        backend = "system"
    linker_version = None
    if linker:
        linker = executable(linker, "ELF linker")
        linker_lines = run_output([linker, "--version"], env).splitlines()
        if not linker_lines:
            raise LinkerError(f"selected linker returned an empty version: {linker}")
        linker_version = linker_lines[0]
        expected = r"\bmold\b" if backend == "mold" else r"\bLLD\b"
        if re.search(expected, linker_version) is None:
            raise LinkerError(f"selected {backend} has an unexpected version: {linker_version!r}")
    return {
        "backend": backend, "driver": driver, "driver_kind": "clang" if clang else "system",
        "driver_version": driver_version, "linker": linker, "linker_version": linker_version,
    }


def inherited_flags(env: dict[str, str]) -> list[str]:
    # Match Cargo's environment precedence, including an explicitly empty value.
    if "CARGO_ENCODED_RUSTFLAGS" in env:
        value = env["CARGO_ENCODED_RUSTFLAGS"]
        return value.split(SEPARATOR) if value else []
    for key in ("RUSTFLAGS", f"{TARGET_KEY}_RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS"):
        if key in env:
            return env[key].split()
    return []


def configure_environment(inherited: dict[str, str]) -> dict[str, str]:
    """Idempotently bind release-owned flags; preserve unrelated caller flags."""
    selection = select_linker(inherited)
    env = dict(inherited)
    cpu = env.get("RELEASE_TARGET_CPU", "native")
    if re.fullmatch(r"[A-Za-z0-9._+-]+", cpu) is None:
        raise LinkerError("RELEASE_TARGET_CPU contains unsupported characters")
    owned = {
        "target-cpu": cpu,
        "linker": selection["driver"],
        "linker-flavor": "gcc",
        # Opt out of rustc's automatic bundled LLD selection. Clang invokes the
        # selected absolute ELF linker instead (including system LLD).
        "linker-features": "-lld",
        "link-self-contained": "-linker",
    }
    linker_arg = f"--ld-path={selection['linker']}" if selection["linker"] else None
    flags = inherited_flags(env)
    retained = []
    index = 0
    while index < len(flags):
        flag = flags[index]
        # Cargo owns output paths and filenames. Ambient overrides can make
        # rustc ignore its extra-filename metadata or overwrite artifacts.
        if flag.startswith("-o") or flag == "--out-dir" or flag.startswith("--out-dir="):
            raise LinkerError("raw Rust output path flags conflict with Cargo-managed artifacts")
        consumed = 1
        value = None
        if flag in {"-C", "--codegen"}:
            if index + 1 == len(flags):
                raise LinkerError(f"missing value after {flag}")
            value = flags[index + 1]
            consumed = 2
        elif flag.startswith("-C"):
            value = flag[2:]
        elif flag.startswith("--codegen="):
            value = flag[len("--codegen="):]
        if value is not None:
            key, _, argument = value.partition("=")
            if key in owned:
                # These selectors are authoritative, not append-only overrides.
                index += consumed
                continue
            if key == "extra-filename":
                raise LinkerError("raw -Cextra-filename conflicts with Cargo-managed artifacts")
            if key in {"opt-level", "lto", "codegen-units", "debuginfo", "incremental", "embed-bitcode"}:
                raise LinkerError(f"raw -C{key} conflicts with release profiles; use Cargo profile settings instead")
            if key == "linker-plugin-lto" and argument not in {"no", "off", "false", "n", "0"}:
                raise LinkerError("linker-plugin-lto is not supported; use the Cargo release LTO profile")
            if key in {"link-arg", "link-args"}:
                arguments = [argument] if key == "link-arg" else argument.split()
                selectors = [arg for arg in arguments if arg.startswith(("-fuse-ld", "--ld-path", "-B"))]
                if selectors:
                    if key == "link-arg" and argument == linker_arg:
                        index += consumed
                        continue
                    raise LinkerError("remove raw linker selectors from Rust flags; use RELEASE_LINKER/RELEASE_CLANG")
        retained.extend(flags[index:index + consumed])
        index += consumed
    retained.extend(f"-C{key}={value}" for key, value in owned.items())
    if linker_arg:
        retained.append(f"-Clink-arg={linker_arg}")
    env["CARGO_ENCODED_RUSTFLAGS"] = SEPARATOR.join(retained)
    env[f"{TARGET_KEY}_LINKER"] = str(selection["driver"])
    env["RELEASE_TARGET_CPU"] = cpu
    env["RELEASE_LINKER"] = str(selection["backend"])
    env["RELEASE_CLANG"] = str(selection["driver"]) if selection["driver_kind"] == "clang" else ""
    env["RELEASE_LINKER_PATH"] = str(selection["linker"] or "")
    env["RELEASE_LINKER_CONFIG"] = json.dumps(selection, sort_keys=True)
    return env


def verify_elf(path: Path, backend: str, env: dict[str, str]) -> None:
    with path.open("rb") as stream:
        header = stream.read(20)
    if (len(header) != 20 or header[:7] != b"\x7fELF\x02\x01\x01"
            or header[16:18] not in {b"\x02\x00", b"\x03\x00"}
            or header[18:20] != b"\x3e\x00"):
        raise LinkerError(f"linker did not produce an x86-64 ELF executable: {path}")
    if backend != "system":
        reader = find_tool("readelf", env) or find_tool("llvm-readelf", env, versioned=True)
        if reader is None:
            raise LinkerError("readelf or llvm-readelf is required to verify linker identity")
        comment = run_output([reader, "-p", ".comment", str(path)], env)
        marker = r"\bmold\b" if backend == "mold" else r"Linker:\s+(?:Debian\s+)?LLD\b"
        if re.search(marker, comment) is None:
            raise LinkerError(f"{path}: .comment does not identify the selected {backend} linker")


def check_linker(env: dict[str, str], rustc: str | None = None) -> None:
    """Link tiny local inputs before an expensive build; do not execute them."""
    selection = json.loads(env["RELEASE_LINKER_CONFIG"])
    root = Path(env.get("RELEASE_CACHE_ROOT", "/pool/cache/mcramer/codex"))
    require_output_path(root, external=True)
    if not root.is_absolute() or root == Path("/tmp") or Path("/tmp") in root.parents:
        raise LinkerError("RELEASE_CACHE_ROOT must be an absolute disk-backed path outside /tmp")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="linker-probe.", dir=root) as directory:
        work = Path(directory)
        source = work / "probe.c"
        source.write_text('#include <stdio.h>\nint main(void) { return puts("linker probe") < 0; }\n', encoding="utf-8")
        native = [selection["driver"], "-O2", str(source), "-o", str(work / "native")]
        if selection["linker"]:
            native.append(f"--ld-path={selection['linker']}")
        run_output(native, env, timeout=120)
        verify_elf(work / "native", selection["backend"], env)
        if rustc:
            source = work / "probe.rs"
            source.write_text('fn main() { println!("{}", std::hint::black_box(42)); }\n', encoding="utf-8")
            run_output([
                rustc, "--edition=2024", "--crate-name=codex_linker_probe", "--target", TARGET,
                *inherited_flags(env), "-Copt-level=3", "-Clto=thin", "-Ccodegen-units=1",
                "-Cembed-bitcode=yes", str(source), "-o", str(work / "rust"),
            ], env, timeout=120)
            verify_elf(work / "rust", selection["backend"], env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-native", action="store_true", help="compile/link a tiny C probe (no Rust required)")
    mode.add_argument("--verify-elf", type=Path, help="verify a built executable and the selected linker identity")
    parser.add_argument("--backend", choices=("mold", "lld", "system"), help="expected linker for --verify-elf")
    args = parser.parse_args()
    if args.backend is not None and args.verify_elf is None:
        parser.error("--backend requires --verify-elf")
    try:
        if args.verify_elf:
            if args.backend is None:
                parser.error("--verify-elf requires --backend")
            verify_elf(args.verify_elf, args.backend, dict(os.environ))
            return 0
        env = configure_environment(dict(os.environ))
        if args.check_native:
            check_linker(env)
        print(json.dumps(json.loads(env["RELEASE_LINKER_CONFIG"]), indent=2))
        return 0
    except (OSError, LinkerError) as error:
        print(f"ERROR: release linker: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
