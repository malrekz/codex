#!/usr/bin/env python3
"""Check system development libraries for native GNU/Linux Cargo releases."""
from __future__ import annotations

import os
import subprocess
import sys

TARGET = "x86_64-unknown-linux-gnu"
# voice-host enables v1_28 for each GStreamer crate. CPAL uses ALSA on Linux;
# libcap is required separately by codex-bwrap. Do not lower the native API floor.
DEPENDENCIES = (
    ("libcap", "", "libcap-dev"),
    ("alsa", "", "libasound2-dev"),
    ("gstreamer-1.0", "1.28", "libgstreamer1.0-dev"),
    ("gstreamer-base-1.0", "1.28", "libgstreamer1.0-dev"),
    ("gstreamer-app-1.0", "1.28", "libgstreamer-plugins-base1.0-dev"),
    ("gstreamer-audio-1.0", "1.28", "libgstreamer-plugins-base1.0-dev"),
)


def pkg_config_environment(inherited: dict[str, str]) -> dict[str, str]:
    """Resolve pkg-config-rs overrides for this native (HOST == TARGET) build."""
    env = dict(inherited)
    for name in ("PKG_CONFIG", "PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR"):
        for key in (f"{name}_{TARGET}", f"{name}_{TARGET.replace('-', '_')}", f"HOST_{name}", name):
            if key in inherited:
                # An explicitly empty value takes precedence too. Never fall
                # back to another SDK or rewrite the caller's environment.
                env[name] = inherited[key]
                break
    return env


def check_dependencies(inherited: dict[str, str]) -> int:
    env = pkg_config_environment(inherited)
    tool = env.get("PKG_CONFIG", "pkg-config")
    failed = False
    for module, minimum, package in DEPENDENCIES:
        requirement = f"{module} >= {minimum}" if minimum else module
        disabled = module.upper().replace("-", "_") + "_NO_PKG_CONFIG"
        if disabled in inherited:
            print(f"ERROR: {disabled} disables the required {module} probe; unset it.", file=sys.stderr)
            failed = True
            continue
        try:
            result = subprocess.run(
                [tool, "--print-errors", "--exists", requirement],
                env=env, encoding="utf-8", errors="backslashreplace",
                capture_output=True, check=False, timeout=30,
            )
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            print(f"ERROR: native build dependency check could not run {tool!r}: {error}", file=sys.stderr)
            return 1
        if result.returncode:
            failed = True
            print(f"ERROR: required {requirement} is unavailable via {tool!r}; install {package}.", file=sys.stderr)
            if result.stderr.strip():
                print(result.stderr.strip(), file=sys.stderr)
    if failed:
        print(
            "ERROR: native Cargo release prerequisites are not satisfied. "
            "On Debian install pkg-config libcap-dev libasound2-dev "
            "libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev; "
            "both GStreamer development packages must be >= 1.28. "
            "Check the selected PKG_CONFIG executable and search-path overrides "
            "if matching packages are already installed. No packages were installed or changed.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(check_dependencies(dict(os.environ)))
