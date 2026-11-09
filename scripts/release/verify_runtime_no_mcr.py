#!/usr/bin/env python3
"""Fail if runtime Rust source reads audit-only .mcr output."""
from __future__ import annotations

import argparse
from pathlib import Path
import re

READ_PATTERN = re.compile(r"(?:include_str!|include_bytes!|read_to_string|read_to_end|read_file|canonicalize|PathBuf::from|join)\([^\n]*\.mcr", re.IGNORECASE)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.repo_root.resolve()
    violations: list[str] = []
    for path in sorted((root / "codex-rs").rglob("*.rs")):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(lines, 1):
            stripped = line.lstrip()
            if stripped.startswith("//") or stripped.startswith("*"):
                continue
            if READ_PATTERN.search(line):
                violations.append(f"{path.relative_to(root)}:{number}: {line.strip()}")
    if violations:
        for violation in violations:
            print(violation)
        return 1
    print("ok: runtime Rust source does not read .mcr audit output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
