#!/usr/bin/env python3
"""Run release tools with the repository's installed, exact GNU Rust toolchain.

Selecting Cargo through rustup alone does not override Cargo's RUSTC/RUSTDOC
settings. Resolve and bind all three executables so build.rs compiler detection
cannot accidentally use the operator's floating nightly. No toolchain install,
registry edit, lockfile update, or global environment change is performed.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
from typing import NoReturn

# Explicit trusted sibling imports remain valid under PYTHONSAFEPATH=1.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_linker

TARGET = "x86_64-unknown-linux-gnu"


class ToolchainError(Exception):
    """An unsupported selection or an unavailable/mismatched installed tool."""


def pinned_channel(repo_root: Path) -> str:
    path = repo_root / "codex-rs/rust-toolchain.toml"
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    toolchain = data.get("toolchain")
    channel = toolchain.get("channel") if isinstance(toolchain, dict) else None
    if not isinstance(channel, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", channel):
        raise ToolchainError(f"{path}: release builds require an exact stable version")
    return channel


def output(command: list[str], env: dict[str, str]) -> str:
    result = subprocess.run(command, env=env, encoding="utf-8", errors="backslashreplace", capture_output=True, check=False, timeout=30)
    if result.returncode:
        detail = result.stderr.strip() or f"exit status {result.returncode}"
        raise ToolchainError(f"{command[0]} {command[1:]}: {detail}")
    return result.stdout.strip()


def release_environment(
    repo_root: Path, requested: str | None, inherited: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    channel = pinned_channel(repo_root)
    qualified = f"{channel}-{TARGET}"
    selection = requested if requested is not None else inherited.get("RELEASE_RUST_TOOLCHAIN")
    if selection is not None and selection not in {channel, qualified}:
        raise ToolchainError(
            f"unsupported release toolchain {selection!r}; repository requires {channel} "
            f"({TARGET}). Remove the override or select {channel}. "
            "Floating/nightly overrides are not supported by this locked release."
        )
    if inherited.get("RUSTC_BOOTSTRAP") not in {None, "", "-1"}:
        raise ToolchainError("release builds require stable Rust; unset RUSTC_BOOTSTRAP")

    env = dict(inherited)
    # A fully qualified name also avoids an operator's rustup default-host override.
    env.update(
        RUSTUP_TOOLCHAIN=qualified,
        RUSTUP_AUTO_INSTALL="0",
        RELEASE_RUST_TOOLCHAIN=channel,
        CARGO_BUILD_TARGET=TARGET,
    )
    rustup = shutil.which("rustup", path=env.get("PATH", os.defpath))
    if rustup is None:
        raise ToolchainError(f"rustup is required with the installed {qualified} toolchain")

    tools: dict[str, str] = {}
    for name in ("rustc", "cargo", "rustdoc"):
        resolved = output([rustup, "which", "--toolchain", qualified, name], env)
        path = Path(resolved)
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            raise ToolchainError(f"rustup returned an invalid {name} executable: {resolved!r}")
        tools[name] = str(path)
    if len({str(Path(path).parent) for path in tools.values()}) != 1:
        raise ToolchainError("rustup returned tools from different toolchain directories")

    env.update(
        RUSTC=tools["rustc"],
        RUSTDOC=tools["rustdoc"],
        CARGO_BUILD_RUSTC=tools["rustc"],
        CARGO_BUILD_RUSTDOC=tools["rustdoc"],
    )
    # Raw `cargo` in a child shell must use the same installation too. Keep the
    # original PATH and cache/wrapper variables for nextest, sccache and native tools.
    env["PATH"] = str(Path(tools["cargo"]).parent) + os.pathsep + env.get("PATH", os.defpath)

    verbose = output([tools["rustc"], "-vV"], env)
    fields = dict(line.split(": ", 1) for line in verbose.splitlines() if ": " in line)
    if fields.get("release") != channel or fields.get("host") != TARGET:
        raise ToolchainError(
            f"resolved rustc does not match {qualified}: "
            f"release={fields.get('release')!r}, host={fields.get('host')!r}"
        )
    # allocative 0.3.6 uses this output, not the Cargo version, to enable its
    # nightly-only impl. Reject a mislabeled custom toolchain as well.
    for name in ("rustc", "cargo", "rustdoc"):
        version = output([tools[name], "--version"], env)
        words = version.split()
        if words[:2] != [name, channel] or "nightly" in version or "dev" in version:
            raise ToolchainError(f"resolved {name} is not stable {channel}: {version!r}")
    env = linux_linker.configure_environment(env)
    return env, tools


def exec_command(command: list[str], env: dict[str, str], tools: dict[str, str]) -> NoReturn:
    # Direct cargo/rustc/rustdoc invocations must not pass through ambient shims.
    command[0] = tools.get(command[0], command[0])
    os.execvpe(command[0], command, env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--toolchain", help="must match the repository's exact stable pin")
    parser.add_argument("--check", action="store_true", help="verify installed tools without running a command")
    parser.add_argument("--check-linker", action="store_true", help="with --check, link C and ThinLTO Rust probes")
    parser.add_argument("--print-build-env", action="store_true", help="emit release-owned NUL-separated environment assignments")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if sum((args.check, args.print_build_env, bool(command))) != 1:
        parser.error("supply --check, --print-build-env, or -- followed by a command")
    if args.check_linker and not args.check:
        parser.error("--check-linker requires --check")
    try:
        env, tools = release_environment(args.repo_root, args.toolchain, dict(os.environ))
        if args.print_build_env:
            for key in linux_linker.BUILD_ENV_KEYS:
                sys.stdout.buffer.write(f"{key}={env[key]}\0".encode("utf-8"))
            return 0
        if args.check:
            if args.check_linker:
                linux_linker.check_linker(env, tools["rustc"])
            print(f"release Rust: {env['RUSTUP_TOOLCHAIN']} ({tools['rustc']})", file=sys.stderr)
            selection = env["RELEASE_LINKER_CONFIG"]
            print(f"release linker: {selection}", file=sys.stderr)
            return 0
        exec_command(command, env, tools)
    except (ToolchainError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"ERROR: release Rust: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
