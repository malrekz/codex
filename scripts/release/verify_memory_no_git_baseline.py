#!/usr/bin/env python3
"""Fail if memory runtime source initializes or invokes Git baseline state."""
from __future__ import annotations

import argparse
from pathlib import Path
import re

FORBIDDEN = [
    re.compile(r"ensure_git_baseline_repository|diff_since_latest_init|reset_git_repository|GitBaseline(?:Diff|Change)"),
    re.compile(r"(?:codex_git_utils|gix::|git2::)"),
    re.compile(r"(?:Command|process)::new\(\s*['\"]git['\"]"),
    re.compile(r"git\s+(?:init|submodule)"),
]
ROOTS = ("codex-rs/memories", "codex-rs/ext/memories")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.repo_root.resolve()
    violations: list[str] = []
    for relative_root in ROOTS:
        base = root / relative_root
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.rs")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                continue
            for number, line in enumerate(lines, 1):
                stripped = line.lstrip()
                if stripped.startswith("//") or stripped.startswith("*"):
                    continue
                if any(pattern.search(line) for pattern in FORBIDDEN):
                    violations.append(f"{path.relative_to(root)}:{number}: {line.strip()}")
    if violations:
        for violation in violations:
            print(violation)
        return 1
    print("ok: memory runtime source does not initialize or invoke Git baselines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
