#!/usr/bin/env python3
"""Export completed, byte-preserving instruction assets for a patched checkout.

This exporter is deliberately separate from ``instruct.pl``. The latter creates
normalized audit material, while this module copies explicitly selected source
bytes and resolves registered static Rust string expressions without executing
source code. It writes one atomically replaced ``config-instructions`` directory
and a manifest describing every inventory entry, including materialized static
values, dynamic source references, and excluded surfaces.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import re
from typing import Any, Iterable

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_safety import ReleaseSafetyError, require_output_path


EXPORTER_VERSION = "1.1"
SCHEMA_VERSION = 2
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 4096
_READ_CHUNK = 1024 * 1024


class ExportError(ValueError):
    """Raised for an invalid inventory or unsafe export input."""


def _fail(message: str) -> "NoReturn":
    raise ExportError(message)


def _safe_relative(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not value:
        _fail(f"{field} must be a non-empty relative path")
    if "\0" in value or "\\" in value:
        _fail(f"{field} contains an unsupported path separator")
    path = Path(value)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        _fail(f"{field} must be relative without traversal: {value!r}")
    return path.as_posix()


def _ensure_no_symlink_components(path: Path, *, allow_missing_leaf: bool = False) -> None:
    """Reject symlinks in every existing component of an absolute path."""
    if not path.is_absolute():
        _fail(f"path must be absolute: {path}")
    current = Path(path.anchor)
    parts = path.parts[1:]
    for index, part in enumerate(parts):
        current /= part
        try:
            entry = current.lstat()
        except FileNotFoundError:
            if allow_missing_leaf and index == len(parts) - 1:
                return
            continue
        if stat.S_ISLNK(entry.st_mode):
            _fail(f"symlink path component is not allowed: {current}")


def _regular_source(path: Path, *, selector: str, source_label: str) -> tuple[os.stat_result, bytes]:
    _ensure_no_symlink_components(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        _fail(f"{selector}: cannot open {source_label} {path}: {error}")
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            _fail(f"{selector}: source is not a single-link regular file: {path}")
        if before.st_size > MAX_FILE_BYTES:
            _fail(f"{selector}: source exceeds {MAX_FILE_BYTES} bytes: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, _READ_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE_BYTES:
                _fail(f"{selector}: source grew beyond {MAX_FILE_BYTES} bytes: {path}")
            chunks.append(chunk)
        after = os.fstat(fd)
        if (after.st_dev, after.st_ino, after.st_size) != (before.st_dev, before.st_ino, total):
            _fail(f"{selector}: source changed while it was read: {path}")
        return after, b"".join(chunks)
    finally:
        os.close(fd)


def _resolve_under_root(root: Path, relative: str, *, selector: str, label: str) -> Path:
    if not root.is_absolute():
        _fail(f"{selector}: approved {label} root must be absolute: {root}")
    _ensure_no_symlink_components(root)
    candidate = root / _safe_relative(relative, field=f"{selector} {label}")
    _ensure_no_symlink_components(candidate)
    try:
        candidate.relative_to(root)
    except ValueError:
        _fail(f"{selector}: {label} escaped approved root: {candidate}")
    return candidate


def _approved_roots(repo_root: Path, codex_home: Path | None, instruction_root: Path | None) -> tuple[Path, ...]:
    roots: list[Path] = [repo_root]
    for root in (instruction_root, codex_home):
        if root is not None:
            if not root.is_absolute():
                _fail(f"approved source root must be absolute: {root}")
            if root not in roots:
                roots.append(root)
    return tuple(roots)


def _source_path(
    entry: dict[str, Any],
    *,
    repo_root: Path,
    codex_home: Path | None,
    instruction_root: Path | None,
    selector: str,
) -> tuple[Path | None, str | None]:
    source = entry.get("source")
    if source is None:
        source = entry.get("source_path")
    if source is None:
        return None, None
    if not isinstance(source, str) or not source:
        _fail(f"{selector}: source path must be a non-empty string")

    roots = _approved_roots(repo_root, codex_home, instruction_root)
    if source.startswith("$CODEX_HOME/") or source.startswith("CODEX_HOME/"):
        if codex_home is None:
            _fail(f"{selector}: {source} requires --codex-home")
        relative = source.split("/", 1)[1]
        candidate = _resolve_under_root(codex_home, relative, selector=selector, label="CODEX_HOME")
        return candidate, source
    raw = Path(source)
    if raw.is_absolute():
        candidate = raw
        _ensure_no_symlink_components(candidate)
        if not any(candidate == root or root in candidate.parents for root in roots):
            _fail(f"{selector}: source is outside approved roots: {candidate}")
        return candidate, source

    relative = _safe_relative(source, field=f"{selector} source")
    candidates: list[tuple[Path, str]] = [(repo_root / relative, source)]
    if instruction_root is not None:
        candidates.append((instruction_root / relative, f"instruction-root/{relative}"))
    if codex_home is not None:
        candidates.append((codex_home / relative, f"CODEX_HOME/{relative}"))
    for candidate, identity in candidates:
        _ensure_no_symlink_components(candidate)
        if candidate.exists():
            return candidate, identity
    return candidates[0][0], source


def _selector(entry: dict[str, Any], index: int) -> str:
    value = entry.get("selector") or entry.get("canonical_selector")
    if value is None:
        target = entry.get("target")
        if not isinstance(target, str) or not target:
            _fail(f"inventory entry {index} has no selector or target")
        value = "instructions." + target.rsplit(".", 1)[0].replace("/", ".")
    if not isinstance(value, str) or not value or any(char.isspace() for char in value):
        _fail(f"inventory entry {index} has invalid selector: {value!r}")
    return value


def _aliases(entry: dict[str, Any], index: int) -> list[str]:
    aliases = entry.get("aliases", entry.get("compatibility_aliases", []))
    if not isinstance(aliases, list) or not all(isinstance(alias, str) and alias for alias in aliases):
        _fail(f"inventory entry {index} aliases must be an array of non-empty strings")
    return list(dict.fromkeys(aliases))


def _config_key(entry: dict[str, Any]) -> str | None:
    value = entry.get("actual_config_key", entry.get("configuration_key"))
    if value is None:
        bindings = entry.get("config_bindings", [])
        if bindings:
            path = bindings[0].get("path") if isinstance(bindings[0], dict) else None
            if isinstance(path, list) and all(isinstance(part, str) and part for part in path):
                value = ".".join(path)
    if value is None:
        return None
    if not isinstance(value, str) or not value or any(part in {"", ".", ".."} for part in value.split(".")):
        _fail(f"invalid configuration key: {value!r}")
    return value


def _export_policy(entry: dict[str, Any]) -> str:
    value = entry.get("export_policy")
    if value is None:
        kind = entry.get("kind")
        value = {"file": "original_bytes", "const": "source_reference_only", "function": "source_reference_only", "generated": "excluded"}.get(kind)
    if value not in {"original_bytes", "source_reference_only", "excluded"}:
        _fail(f"unsupported export policy: {value!r}")
    return value


def _source_kind(entry: dict[str, Any]) -> str:
    value = entry.get("source_kind")
    if value is None:
        value = {"file": "bundled_file", "const": "embedded_const", "function": "embedded_function", "generated": "operator_authored"}.get(entry.get("kind"), "unknown")
    if not isinstance(value, str) or not value:
        _fail(f"invalid source kind: {value!r}")
    return value


_RUST_STRING_PREFIX = re.compile(r"r(?P<hashes>#{0,255})\"")
_RUST_BINDING = re.compile(
    r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const|static)\s+"
    r"(?P<symbol>[A-Z][A-Z0-9_]*)\s*:\s*&str\s*=\s*"
)


def _rust_string_end(text: str, start: int) -> int | None:
    if start >= len(text):
        return None
    raw = _RUST_STRING_PREFIX.match(text, start)
    if raw is not None:
        marker = '"' + raw.group("hashes")
        end = text.find(marker, raw.end())
        return None if end < 0 else end + len(marker)
    if text[start] != '"':
        return None
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == '"':
            return index + 1
        index += 1
    return None


def _decode_rust_string(text: str, start: int = 0) -> tuple[str, int]:
    raw = _RUST_STRING_PREFIX.match(text, start)
    if raw is not None:
        end = _rust_string_end(text, start)
        if end is None:
            _fail("unterminated Rust raw string literal")
        hashes = raw.group("hashes")
        content_start = raw.end()
        content_end = end - len(hashes) - 1
        return text[content_start:content_end], end
    if start >= len(text) or text[start] != '"':
        _fail("expected a Rust string literal")
    result: list[str] = []
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == '"':
            return "".join(result), index + 1
        if char != "\\":
            result.append(char)
            index += 1
            continue
        index += 1
        if index >= len(text):
            _fail("unterminated Rust string escape")
        escaped = text[index]
        simple = {
            "n": "\n",
            "r": "\r",
            "t": "\t",
            "0": "\0",
            "\\": "\\",
            '"': '"',
            "'": "'",
        }.get(escaped)
        if simple is not None:
            result.append(simple)
            index += 1
            continue
        if escaped == "x":
            digits = text[index + 1 : index + 3]
            if len(digits) != 2 or re.fullmatch(r"[0-9a-fA-F]{2}", digits) is None:
                _fail("invalid Rust hexadecimal string escape")
            result.append(chr(int(digits, 16)))
            index += 3
            continue
        if escaped == "u" and index + 1 < len(text) and text[index + 1] == "{":
            close = text.find("}", index + 2)
            if close < 0:
                _fail("unterminated Rust Unicode string escape")
            digits = text[index + 2 : close].replace("_", "")
            if not digits or re.fullmatch(r"[0-9a-fA-F]{1,6}", digits) is None:
                _fail("invalid Rust Unicode string escape")
            result.append(chr(int(digits, 16)))
            index = close + 1
            continue
        if escaped == "\n":
            index += 1
            while index < len(text) and text[index] in " \t":
                index += 1
            continue
        _fail(f"unsupported Rust string escape: \\{escaped}")
    _fail("unterminated Rust string literal")


def _rust_expression_end(text: str, start: int) -> int | None:
    depth = 0
    index = start
    while index < len(text):
        if text.startswith("//", index):
            newline = text.find("\n", index + 2)
            index = len(text) if newline < 0 else newline + 1
            continue
        if text.startswith("/*", index):
            close = text.find("*/", index + 2)
            if close < 0:
                return None
            index = close + 2
            continue
        string_end = _rust_string_end(text, index)
        if string_end is not None:
            index = string_end
            continue
        char = text[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ";" and depth == 0:
            return index
        index += 1
    return None


def _split_rust_arguments(text: str) -> list[str]:
    arguments: list[str] = []
    start = 0
    depth = 0
    index = 0
    while index < len(text):
        string_end = _rust_string_end(text, index)
        if string_end is not None:
            index = string_end
            continue
        char = text[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            arguments.append(text[start:index].strip())
            start = index + 1
        index += 1
    tail = text[start:].strip()
    if tail:
        arguments.append(tail)
    return arguments


def _find_rust_binding_expression(text: str, symbol: str) -> str | None:
    match = None
    for candidate in _RUST_BINDING.finditer(text):
        if candidate.group("symbol") == symbol:
            match = candidate
            break
    if match is None:
        return None
    end = _rust_expression_end(text, match.end())
    if end is None:
        _fail(f"unterminated Rust binding for {symbol}")
    return text[match.end() : end].strip()


def _rust_macro_body(expression: str, macro: str) -> str | None:
    prefix = f"{macro}!"
    if not expression.startswith(prefix):
        return None
    open_index = expression.find("(", len(prefix))
    if open_index < 0 or not expression.endswith(")"):
        _fail(f"malformed Rust {macro}! expression")
    depth = 0
    close_index = None
    index = open_index
    while index < len(expression):
        string_end = _rust_string_end(expression, index)
        if string_end is not None:
            index = string_end
            continue
        char = expression[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                close_index = index
                break
        index += 1
    if close_index != len(expression) - 1:
        _fail(f"malformed Rust {macro}! expression")
    return expression[open_index + 1 : close_index]


def _resolve_rust_include(
    source_path: Path,
    relative: str,
    *,
    repo_root: Path,
    selector: str,
) -> bytes:
    if not relative or "\0" in relative or "\\" in relative:
        _fail(f"{selector}: invalid include_str! path: {relative!r}")
    candidate = (source_path.parent / relative).absolute()
    _ensure_no_symlink_components(candidate)
    candidate = candidate.resolve(strict=False)
    _ensure_no_symlink_components(candidate)
    try:
        candidate.relative_to(repo_root)
    except ValueError:
        _fail(f"{selector}: include_str! path escaped the repository: {relative!r}")
    _, data = _regular_source(candidate, selector=selector, source_label="included prompt source")
    return data


def _find_rust_symbol_sources(repo_root: Path, symbol: str) -> list[Path]:
    matches: list[Path] = []
    for path in sorted(repo_root.rglob("*.rs")):
        relative = path.relative_to(repo_root).as_posix()
        if any(part in relative for part in ("/tests/", "/test_", "_tests.rs")):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if _find_rust_binding_expression(text, symbol) is not None:
            matches.append(path)
    return matches


def _resolve_rust_static_value(
    source_path: Path,
    source_bytes: bytes,
    symbol: str,
    *,
    repo_root: Path,
    selector: str,
    seen: set[tuple[Path, str]] | None = None,
) -> bytes | None:
    seen = set() if seen is None else seen
    key = (source_path, symbol)
    if key in seen:
        _fail(f"{selector}: cyclic Rust prompt constant reference for {symbol}")
    seen.add(key)
    try:
        try:
            text = source_bytes.decode("utf-8")
        except UnicodeDecodeError:
            _fail(f"{selector}: Rust prompt source is not UTF-8: {source_path}")
        expression = _find_rust_binding_expression(text, symbol)
        if expression is None:
            return None
        include_body = _rust_macro_body(expression, "include_str")
        if include_body is not None:
            arguments = _split_rust_arguments(include_body)
            if len(arguments) != 1:
                _fail(f"{selector}: include_str! for {symbol} must have one path argument")
            relative, end = _decode_rust_string(arguments[0])
            if arguments[0][end:].strip():
                _fail(f"{selector}: include_str! for {symbol} has extra arguments")
            return _resolve_rust_include(source_path, relative, repo_root=repo_root, selector=selector)
        concat_body = _rust_macro_body(expression, "concat")
        if concat_body is not None:
            pieces = _split_rust_arguments(concat_body)
            if not pieces:
                _fail(f"{selector}: concat! for {symbol} is empty")
            resolved = bytearray()
            for piece in pieces:
                value = _resolve_rust_expression(
                    piece,
                    source_path,
                    source_bytes,
                    repo_root=repo_root,
                    selector=selector,
                    seen=seen,
                )
                if value is None:
                    return None
                resolved.extend(value)
            return bytes(resolved)
        return _resolve_rust_expression(
            expression,
            source_path,
            source_bytes,
            repo_root=repo_root,
            selector=selector,
            seen=seen,
        )
    finally:
        seen.remove(key)


def _resolve_rust_expression(
    expression: str,
    source_path: Path,
    source_bytes: bytes,
    *,
    repo_root: Path,
    selector: str,
    seen: set[tuple[Path, str]],
) -> bytes | None:
    expression = expression.strip()
    if not expression:
        return None
    include_body = _rust_macro_body(expression, "include_str")
    if include_body is not None:
        arguments = _split_rust_arguments(include_body)
        if len(arguments) != 1:
            _fail(f"{selector}: include_str! must have one path argument")
        relative, end = _decode_rust_string(arguments[0])
        if arguments[0][end:].strip():
            _fail(f"{selector}: include_str! has extra arguments")
        return _resolve_rust_include(source_path, relative, repo_root=repo_root, selector=selector)
    concat_body = _rust_macro_body(expression, "concat")
    if concat_body is not None:
        pieces = _split_rust_arguments(concat_body)
        if not pieces:
            _fail(f"{selector}: concat! is empty")
        resolved = bytearray()
        for piece in pieces:
            value = _resolve_rust_expression(
                piece,
                source_path,
                source_bytes,
                repo_root=repo_root,
                selector=selector,
                seen=seen,
            )
            if value is None:
                return None
            resolved.extend(value)
        return bytes(resolved)
    try:
        value, end = _decode_rust_string(expression)
    except ExportError:
        value = None
    else:
        if not expression[end:].strip():
            return value.encode("utf-8")
    alias = re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_]*::)+([A-Z][A-Z0-9_]*)", expression)
    if alias is None:
        return None
    alias_symbol = alias.group(1)
    candidates = _find_rust_symbol_sources(repo_root, alias_symbol)
    if len(candidates) != 1:
        _fail(
            f"{selector}: Rust prompt alias {expression} must resolve to one source; "
            f"found {len(candidates)} candidates"
        )
    candidate = candidates[0]
    candidate_stat, candidate_bytes = _regular_source(candidate, selector=selector, source_label="aliased prompt source")
    del candidate_stat
    return _resolve_rust_static_value(
        candidate,
        candidate_bytes,
        alias_symbol,
        repo_root=repo_root,
        selector=selector,
        seen=seen,
    )


def _patch_identity(repo_root: Path) -> list[str] | None:
    series = repo_root / "debian/patches/series"
    if not series.is_file():
        return None
    names = []
    for name in series.read_text(encoding="utf-8").splitlines():
        name = name.strip()
        if not name or name.startswith("#"):
            continue
        names.append(name)
    return names


def _base_identity(repo_root: Path) -> str:
    return repo_root.name or "patched-checkout"


def _write_file(path: Path, data: bytes, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0), mode & 0o777)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                _fail(f"short write while creating {path}")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(path, mode & 0o777, follow_symlinks=False)


def _ensure_parent(path: Path) -> None:
    _ensure_no_symlink_components(path, allow_missing_leaf=True)
    path.mkdir(parents=True, exist_ok=True)
    _ensure_no_symlink_components(path)


def _manifest_entry(
    entry: dict[str, Any],
    *,
    selector: str,
    aliases: list[str],
    config_key: str | None,
    source_kind: str,
    policy: str,
    destination: str | None,
    source_path: str | None,
    source_symbol: str | None,
    source_identity: str | None,
    data: bytes | None,
    mode: int | None,
    operator_authored: bool,
    placeholder: bool,
    exclusion_reason: str | None,
    materialized: bool,
) -> dict[str, Any]:
    return {
        "selector": selector,
        "aliases": aliases,
        "configuration_key": config_key,
        "actual_config_key": config_key,
        "binding_kind": entry.get("binding_kind") or (entry.get("config_bindings") or [{}])[0].get("kind"),
        "source_kind": source_kind,
        "source_path": source_path,
        "source_symbol": source_symbol,
        "source_identity": source_identity,
        "export_policy": policy,
        "destination": destination,
        "byte_length": len(data) if data is not None else None,
        "mode": f"{mode & 0o777:04o}" if mode is not None else None,
        "operator_authored": operator_authored,
        "placeholder": placeholder,
        "materialized": materialized,
        "exclusion_reason": exclusion_reason,
    }


def _inventory_entries(inventory: dict[str, Any]) -> Iterable[dict[str, Any]]:
    for section in ("override_assets", "static_generated_assets", "static_assets", "native_bindings"):
        assets = inventory.get(section, [])
        if not isinstance(assets, list):
            _fail(f"inventory {section} must be an array")
        for entry in assets:
            if not isinstance(entry, dict):
                _fail(f"inventory {section} contains a non-object entry")
            yield entry
    exclusions = inventory.get("exclusions", [])
    if not isinstance(exclusions, list):
        _fail("inventory exclusions must be an array")
    for exclusion in exclusions:
        if not isinstance(exclusion, dict):
            _fail("inventory exclusions contains a non-object entry")
        yield {
            "selector": "excluded." + str(exclusion.get("surface", "unknown")).replace("/", ".").replace(" ", "_"),
            "aliases": [],
            "source_kind": "classified_excluded",
            "export_policy": "excluded",
            "exclusion_reason": exclusion.get("reason", "classified as excluded"),
            "surface": exclusion.get("surface"),
        }
    scanner_exclusions = inventory.get("scanner_exclusions", [])
    if not isinstance(scanner_exclusions, list):
        _fail("inventory scanner_exclusions must be an array")
    for exclusion in scanner_exclusions:
        if not isinstance(exclusion, dict):
            _fail("inventory scanner_exclusions contains a non-object entry")
        pattern = exclusion.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            _fail("inventory scanner_exclusions requires a pattern")
        symbol = exclusion.get("symbol")
        if symbol is not None and (not isinstance(symbol, str) or not symbol):
            _fail("inventory scanner_exclusions symbol must be a non-empty string when present")
        surface = pattern if symbol is None else f"{pattern}::{symbol}"
        selector = "excluded.scanner." + surface.replace("/", ".").replace(" ", "_").replace(":", "_")
        entry = {
            "selector": selector,
            "aliases": [],
            "source_kind": "classified_scanner_exclusion",
            "export_policy": "excluded",
            "exclusion_reason": exclusion.get("reason", "classified as excluded"),
            "surface": surface,
        }
        if symbol is not None:
            entry["source"] = pattern
            entry["source_symbol"] = symbol
        yield entry


def load_inventory(path: Path) -> dict[str, Any]:
    try:
        inventory = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        _fail(f"cannot read inventory {path}: {error}")
    if not isinstance(inventory, dict):
        _fail(f"inventory must be a JSON object: {path}")
    return inventory


def export(
    *,
    repo_root: Path,
    inventory_path: Path,
    output_dir: Path,
    codex_home: Path | None = None,
    instruction_root: Path | None = None,
) -> dict[str, Any]:
    repo_root = repo_root.resolve()
    inventory_path = inventory_path.resolve()
    output_dir = output_dir.absolute()
    try:
        require_output_path(output_dir, allow_detached=True)
    except ReleaseSafetyError as error:
        _fail(str(error))
    if not repo_root.is_dir() or repo_root.is_symlink():
        _fail(f"repository root must be a non-symlink directory: {repo_root}")
    if codex_home is not None:
        codex_home = codex_home.absolute()
    if instruction_root is not None:
        instruction_root = instruction_root.absolute()
    inventory = load_inventory(inventory_path)
    entries = list(_inventory_entries(inventory))
    if len(entries) > MAX_ENTRIES:
        _fail(f"inventory contains more than {MAX_ENTRIES} entries")

    seen_selectors: dict[str, str] = {}
    seen_destinations: dict[str, str] = {}
    manifest_entries: list[dict[str, Any]] = []
    source_material: list[tuple[str, str, bytes, int, str]] = []
    total_bytes = 0

    for index, entry in enumerate(entries):
        selector = _selector(entry, index)
        aliases = _aliases(entry, index)
        for name in [selector, *aliases]:
            previous = seen_selectors.get(name)
            if previous is not None:
                _fail(f"duplicate selector {name!r}: {previous} and {selector}")
            seen_selectors[name] = selector
        policy = _export_policy(entry)
        source_kind = _source_kind(entry)
        destination_value = entry.get("destination", entry.get("target"))
        destination = _safe_relative(destination_value, field=f"{selector} destination") if destination_value else None
        if destination is not None:
            previous = seen_destinations.get(destination)
            if previous is not None:
                _fail(f"duplicate destination {destination!r}: {previous} and {selector}")
            seen_destinations[destination] = selector
        source, source_identity = _source_path(
            entry,
            repo_root=repo_root,
            codex_home=codex_home,
            instruction_root=instruction_root,
            selector=selector,
        )
        source_symbol = entry.get("source_symbol", entry.get("symbol"))
        if source_symbol is not None and (not isinstance(source_symbol, str) or not source_symbol):
            _fail(f"{selector}: source symbol must be a non-empty string")
        operator_authored = bool(entry.get("operator_authored", entry.get("kind") == "generated"))
        placeholder = bool(entry.get("placeholder", entry.get("kind") == "generated"))
        exclusion_reason = entry.get("exclusion_reason")
        data: bytes | None = None
        mode: int | None = None
        materialized = False
        source_manifest_path: str | None = source_identity
        if policy == "original_bytes":
            if source is None:
                if operator_authored and placeholder:
                    _fail(f"{selector}: required operator-authored source is unavailable")
                _fail(f"{selector}: original_bytes export requires a source path")
            try:
                source_stat, data = _regular_source(source, selector=selector, source_label="source")
            except OSError as error:
                _fail(f"{selector}: cannot read source {source}: {error}")
            mode = stat.S_IMODE(source_stat.st_mode)
            total_bytes += len(data)
            if total_bytes > MAX_TOTAL_BYTES:
                _fail(f"instruction export exceeds aggregate limit {MAX_TOTAL_BYTES} bytes")
            if destination is None:
                _fail(f"{selector}: original_bytes export requires a destination")
            source_material.append((selector, destination, data, mode, source_manifest_path or str(source)))
            materialized = True
        elif policy == "source_reference_only":
            if source is None:
                _fail(f"{selector}: source_reference_only requires a source path")
            source_stat, source_bytes = _regular_source(source, selector=selector, source_label="source")
            mode = stat.S_IMODE(source_stat.st_mode)
            source_manifest_path = source_identity or str(source)
            if source_kind == "embedded_const" and source_symbol:
                data = _resolve_rust_static_value(
                    source,
                    source_bytes,
                    source_symbol,
                    repo_root=repo_root,
                    selector=selector,
                )
                if data is None:
                    _fail(
                        f"{selector}: embedded constant {source_symbol} is not a static prompt value; "
                        "use an authoritative prompt file or classify it as a dynamic source"
                    )
                total_bytes += len(data)
                if total_bytes > MAX_TOTAL_BYTES:
                    _fail(f"instruction export exceeds aggregate limit {MAX_TOTAL_BYTES} bytes")
                if destination is None:
                    _fail(f"{selector}: resolved embedded constant requires a destination")
                source_material.append((selector, destination, data, mode, source_manifest_path))
                materialized = True
            elif not exclusion_reason:
                exclusion_reason = "source_reference_only: dynamic source has no standalone prompt bytes"
        else:
            if not exclusion_reason:
                exclusion_reason = entry.get("notes") or "explicitly classified as excluded"
            placeholder = bool(entry.get("placeholder", entry.get("kind") == "generated"))
        manifest_entries.append(
            _manifest_entry(
                entry,
                selector=selector,
                aliases=aliases,
                config_key=_config_key(entry),
                source_kind=source_kind,
                policy=policy,
                destination=destination,
                source_path=source_manifest_path,
                source_symbol=source_symbol,
                source_identity=source_identity,
                data=data,
                mode=mode,
                operator_authored=operator_authored,
                placeholder=placeholder,
                exclusion_reason=exclusion_reason,
                materialized=materialized,
            )
        )

    manifest_entries.sort(key=lambda value: value["selector"])
    output_parent = output_dir.parent
    try:
        require_output_path(output_dir, allow_detached=True)
    except ReleaseSafetyError as error:
        _fail(str(error))
    _ensure_parent(output_parent)
    _ensure_no_symlink_components(output_parent)
    temp_dir = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.tmp-", dir=output_parent))
    old_dir: Path | None = None
    try:
        for selector, destination, data, mode, source_label in source_material:
            target = temp_dir / destination
            _ensure_no_symlink_components(target.parent, allow_missing_leaf=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            _ensure_no_symlink_components(target.parent)
            _write_file(target, data, mode)
            if target.read_bytes() != data:
                _fail(f"{selector}: destination bytes changed after write: {destination}")

        generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "exporter_version": EXPORTER_VERSION,
            "generated_at_utc": generated_at,
            "source_identity": _base_identity(repo_root),
            "patch_series_identity": _patch_identity(repo_root),
            "entries": manifest_entries,
        }
        manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
        _write_file(temp_dir / "manifest.json", manifest_bytes, 0o644)
        index = (
            "# Completed configuration instructions\n\n"
            "This directory is build and audit output from the release exporter. "
            "Runtime Codex never reads `.mcr`. Users may copy selected exported "
            "files into `CODEX_HOME` after review. Every materialized instruction "
            "file is copied byte-for-byte from the canonical prompt file or the "
            "resolved static Rust instruction value; no normalized or placeholder "
            "prompt content is emitted. Native configuration keys and "
            "`instruction_overrides` selectors use different namespaces. "
            "Operator-authored entries require user-provided source files. "
            "Dynamic source references remain metadata-only because they require "
            "runtime values.\n"
        ).encode("utf-8")
        _write_file(temp_dir / "INDEX.md", index, 0o644)
        for path in (temp_dir / "manifest.json", temp_dir / "INDEX.md"):
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        directory_fd = os.open(temp_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

        if output_dir.exists() or output_dir.is_symlink():
            if output_dir.is_symlink() or not output_dir.is_dir():
                _fail(f"completed output is not a directory: {output_dir}")
            old_dir = output_parent / f".{output_dir.name}.old-{os.getpid()}"
            _ensure_no_symlink_components(old_dir, allow_missing_leaf=True)
            os.replace(output_dir, old_dir)
        try:
            os.replace(temp_dir, output_dir)
        except BaseException:
            if old_dir is not None and not output_dir.exists():
                os.replace(old_dir, output_dir)
            raise
        if old_dir is not None:
            if old_dir.parent != output_parent:
                _fail("stale output escaped completed directory parent")
            shutil.rmtree(old_dir)
        parent_fd = os.open(output_parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    except BaseException:
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        if old_dir is not None and old_dir.exists() and not output_dir.exists():
            os.replace(old_dir, output_dir)
        raise
    return manifest


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--codex-home", type=Path, default=None)
    parser.add_argument("--instruction-root", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    inventory = (args.inventory or repo_root / "scripts/release/instruction_inventory.json").resolve()
    try:
        manifest = export(
            repo_root=repo_root,
            inventory_path=inventory,
            output_dir=args.output_dir,
            codex_home=args.codex_home,
            instruction_root=args.instruction_root,
        )
    except (ExportError, OSError, json.JSONDecodeError) as error:
        print(f"error: instruction export failed: {error}", file=sys.stderr)
        return 1
    print(f"ok: exported {len(manifest['entries'])} instruction inventory entries to {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
