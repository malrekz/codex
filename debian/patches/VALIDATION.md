# Patch and release validation

This task is validated without Rust compilation. No Cargo build/test, `rustc`,
`rustup` compilation, Bazel compilation, Rust binary build, or Rust binary
execution is claimed or permitted.

## Strict patch checks

A disposable checkout is created from pristine `HEAD`; this run used a no-local
Git clone, then copied the working tree’s patch files into that checkout. Each
series entry is checked with
`git apply --check --whitespace=error`, applied with
`git apply --whitespace=error`, and then checked in reverse order with
`git apply --reverse --check --whitespace=error`. The final series has passed
both forward and reverse checks. `git diff --check` is run on the release overlay
and on applied disposable trees.

## Executed source-level checks

The following checks are permitted and were run:

- Python exporter fixture tests covering byte-preserving CRLF, missing final
  newline, empty files, duplicates, traversal, symlinks, missing/oversized files,
  stale cleanup, atomic replacement, custom/override files, operator
  metadata, and idempotent reruns.
- Python fake-pipeline ordering test proving patch application, inventory
  validation, completed export, source contracts, schema, and compiler order.
- Python instruction-inventory tests and the prompt inventory contract verifier.
- The model-facing surface scanner, including explicit excluded UI/data/schema/
  parser/sandbox/enforcement classifications and dynamic tool-description
  registration.
- Bytecode-free Python syntax compilation for modified Python helpers.
- `perl -c scripts/release/instruct.pl` and `bash -n
  scripts/release/build-codex.sh`.
- Python/SQLite migration and memory SQL checks supplied by the release helpers.
- Static scans proving runtime code does not read `.mcr`, memory roots do not
  initialize Git or submodules, and no forbidden baseline helper remains in the
  applied memory source.
- Duplicate patch-target checks, allowed-path checks, goal path/dispatch fixture
  checks, and `git diff --check`.

These checks prove source contracts, patch applicability, exporter behavior, and
static policy. Export validation checks exact bytes, lengths, modes, and atomic
replacement without calculating or comparing content hashes. They do not prove
Rust type checking, async API compatibility,
linking, schema generation by Rust, or live local/remote app-server behavior.

## Completed export contract

The common exporter is `scripts/release/export_config_instructions.py`. After
successful patch application, an explicitly authorized build force-recreates
`${REPO_ROOT}/.mcr/COMPLETED/` in the authored checkout, then the exporter recreates
`${REPO_ROOT}/.mcr/COMPLETED/config-instructions/` through a temporary sibling
directory. It copies canonical prompt files exactly, resolves static
`source_reference_only` constants to their exact prompt bytes, and records
dynamic constructors without fabricating prompt content. It writes `manifest.json`
and `INDEX.md`, rejects unsafe sources/destinations, bounds each file and the
aggregate, flushes and syncs where supported, and atomically replaces the
instruction directory. After schema generation, the build atomically copies the
generated `config.schema.json` to `${REPO_ROOT}/.mcr/COMPLETED/` and renders
`config.toml` from that regenerated schema and the patched instruction inventory.
Release writers refuse mirror checkout destinations, including cache and output
overrides; completed exports require the authored checkout. Runtime Codex never
reads `.mcr`; optional audit materialization remains separate.
