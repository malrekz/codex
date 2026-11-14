#!/usr/bin/env python3
"""Scan patched Rust sources for unregistered model-facing instruction assets.

The scanner is intentionally conservative at the model boundary and explicit
about exclusions.  It never executes Rust, expands macros, or reads `.mcr`.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
from pathlib import Path
import re
import sys
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_safety import require_output_path


MODEL_ROOTS = (
    "codex-rs/prompts/",
    "codex-rs/models-manager/prompt.md",
    "codex-rs/collaboration-mode-templates/templates/",
    "codex-rs/core/templates/",
    "codex-rs/ext/goal/templates/",
    "codex-rs/ext/image-generation/",
    "codex-rs/ext/web-search/",
    "codex-rs/ext/memories/templates/",
    "codex-rs/memories/write/templates/",
    "codex-rs/tui/assets/prompt",
    "codex-rs/protocol/src/prompts/",
)
EXCLUDED_PATH_HINTS = (
    "/tests/",
    "/fixtures/",
    "_tests.rs",
    "/schemas/",
    "/sandbox/",
    "/parser/",
)
CONST_NAME = re.compile(
    r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?const\s+([A-Z][A-Z0-9_]*)\s*:\s*&str\s*="
)
INCLUDE = re.compile(r"include_str!\(\s*\"([^\"]+)\"\s*\)")


def is_model_path(relative: str) -> bool:
    return any(relative == root or relative.startswith(root) for root in MODEL_ROOTS)


def is_excluded_hint(relative: str) -> bool:
    return any(hint in relative for hint in EXCLUDED_PATH_HINTS)


def load_inventory(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"inventory must be an object: {path}")
    return data


def inventory_index(inventory: dict[str, Any]) -> tuple[set[str], set[tuple[str, str]], list[dict[str, str]]]:
    sources: set[str] = set()
    symbols: set[tuple[str, str]] = set()
    classifications: list[dict[str, str]] = []
    for section in ("override_assets", "static_assets", "static_generated_assets", "native_bindings"):
        assets = inventory.get(section, [])
        if not isinstance(assets, list):
            raise ValueError(f"inventory {section} must be an array")
        for asset in assets:
            if not isinstance(asset, dict):
                raise ValueError(f"inventory {section} contains a non-object")
            source = asset.get("source") or asset.get("source_path")
            if isinstance(source, str) and source and not source.startswith(("$CODEX_HOME/", "CODEX_HOME/")):
                sources.add(source)
            symbol = asset.get("symbol") or asset.get("source_symbol")
            if isinstance(source, str) and isinstance(symbol, str) and source and symbol:
                symbols.add((source, symbol))
    all_exclusions = [*inventory.get("exclusions", []), *inventory.get("scanner_exclusions", [])]
    for exclusion in all_exclusions:
        if isinstance(exclusion, dict):
            pattern = exclusion.get("pattern") or exclusion.get("surface")
            reason = exclusion.get("reason")
            symbol = exclusion.get("symbol")
            if isinstance(pattern, str) and isinstance(reason, str):
                if symbol is not None and not isinstance(symbol, str):
                    raise ValueError("inventory scanner exclusion symbol must be a string")
                classification = {"pattern": pattern, "reason": reason}
                if isinstance(symbol, str) and symbol:
                    classification["symbol"] = symbol
                classifications.append(classification)
    return sources, symbols, classifications


def classified(
    relative: str,
    classifications: list[dict[str, str]],
    symbol: str | None = None,
) -> bool:
    for item in classifications:
        item_symbol = item.get("symbol")
        if item_symbol is not None and item_symbol != symbol:
            continue
        if fnmatch.fnmatch(relative, item["pattern"]) or item["pattern"] in relative:
            return True
    return False


def resolve_include(source: Path, include: str, repo_root: Path) -> str | None:
    candidate = (source.parent / include).resolve()
    try:
        relative = candidate.relative_to(repo_root).as_posix()
    except ValueError:
        return None
    return relative


def scan(repo_root: Path, inventory_path: Path) -> dict[str, Any]:
    inventory = load_inventory(inventory_path)
    registered_sources, registered_symbols, classifications = inventory_index(inventory)
    findings: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    rust_root = repo_root / "codex-rs"
    for source in sorted(rust_root.rglob("*.rs")):
        relative_source = source.relative_to(repo_root).as_posix()
        if is_excluded_hint(relative_source):
            continue
        text = source.read_text(encoding="utf-8")
        for include in INCLUDE.findall(text):
            relative = resolve_include(source, include, repo_root)
            if relative is None or not is_model_path(relative) or classified(relative, classifications):
                continue
            key = ("include_str", relative, relative_source)
            if relative not in registered_sources and key not in seen:
                seen.add(key)
                findings.append({"kind": "include_str", "source": relative, "owner": relative_source})
        if not is_model_path(relative_source) and not any(token in relative_source for token in ("prompts", "tool", "review", "permission", "guardian", "memory", "goal", "realtime", "thread")):
            continue
        for symbol in CONST_NAME.findall(text):
            if symbol.endswith(("PROMPT", "INSTRUCTIONS", "DESCRIPTION", "TEXT", "MESSAGE", "PREFIX", "SUFFIX", "GUIDANCE", "TEMPLATE")):
                key = (relative_source, symbol)
                if key not in registered_symbols and key not in seen and not classified(relative_source, classifications, symbol):
                    seen.add(key)
                    findings.append({"kind": "const", "source": relative_source, "symbol": symbol})
    for source in sorted(repo_root.rglob("*.md")):
        relative = source.relative_to(repo_root).as_posix()
        if is_model_path(relative) and not classified(relative, classifications) and relative not in registered_sources:
            findings.append({"kind": "model_file", "source": relative})
    dynamic = inventory.get("dynamic_bindings", [])
    dynamic_paths = {
        ".".join(item.get("path", []))
        for item in dynamic
        if isinstance(item, dict) and isinstance(item.get("path"), list)
    }
    if "instruction_overrides.tools.descriptions.<namespace.tool>" not in dynamic_paths:
        findings.append({"kind": "dynamic_tool_description", "source": "instruction_overrides.tools.descriptions.<namespace.tool>"})
    return {
        "schema_version": 1,
        "registered_sources": len(registered_sources),
        "registered_symbols": len(registered_symbols),
        "findings": findings,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    inventory = (args.inventory or repo_root / "scripts/release/instruction_inventory.json").resolve()
    try:
        if args.report is not None:
            require_output_path(args.report, allow_detached=True)
        report = scan(repo_root, inventory)
        if args.report is not None:
            require_output_path(args.report, allow_detached=True)
            args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"error: instruction surface scan failed: {error}", file=sys.stderr)
        return 1
    if report["findings"]:
        print("error: unregistered model-facing instruction surfaces:", file=sys.stderr)
        for finding in report["findings"]:
            print("  - " + json.dumps(finding, sort_keys=True), file=sys.stderr)
        return 1
    print(f"ok: instruction surface scan ({report['registered_sources']} sources, {report['registered_symbols']} symbols)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
