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

## December 4, 2026: 0.172.0 memory-write build repair and mirror refresh

The development baseline was `ff5bcb307b8c233c0fc9a0c95d87b4f9b22cda44`
and the upstream compatibility target was
`0192da5b9ba0973d6582a93de1a396e46d449cc4` (gitlab/mcr/main).
The uploaded build log reported four rustc type errors and recursion-depth
warnings in three libraries. The new patch corrects the types without disabling
the diagnostics or changing Cargo's release job budget.

Connector-based source validation inspected all ten patches: 112 file
operations on 98 distinct targets and 239 hunks, including 17 new paths that
are absent from the pinned mirror. Ordered exact hunk context was checked on
the actual retrieved source bytes; affected forward/reverse contexts were also
reviewed, and no hunk count or added-line trailing whitespace issue remains.
A local Git fixture verified that strict cached apply and reverse-check support
the shortened interior context used by the refreshed review import hunk.
This was not a full Git checkout or a Rust compilation.

The source contract now checks the three library recursion limits. The
disposable-index integration suite accepts `RELEASE_PATCH_TEST_BASE_REF`
and includes a regression test for missing, low, and duplicate recursion
attributes. Run the mirror checks documented in README.md in a checkout with
the complete Git object database, followed by
`make build VERSION=0.172.0 RELEASE_JOBS=2` after manual integration.
The Rust regression tests, complete Git-index application, source-contract
execution on the full reconciled tree, schema regeneration, and release build
remain target-host validation obligations; no passing Rust build is claimed.

## Continuation: snapshot reliability and validation alignment

Patch `0011` adds regression coverage for persistent OS-backed lock ownership,
private snapshot file modes, mode-only changes, unchanged-file fast paths,
corrupt baseline detection, and interrupted-generation recovery. The added
patch was constructed against the ordered post-0010 mirror source and checked
forward and reverse at the hunk level. Strict real Git cached application and
reverse application were also executed against a local fixture containing the
refreshed review and permission hunk contexts; this fixture was not a full
source checkout.

The generic reconciled runner pins an explicit base before allocating a
worktree. The Rust validator and Makefile test target use the release toolchain
selection and bounded Cargo jobs. Added fake-tool regression tests cover an
explicit branch that differs from HEAD and rejection of a missing base ref.
These regression tests and the Rust runtime tests still need execution in the
complete checkout. No Rust build, generated schema comparison, or runtime
success is claimed.

The final refinement of patch 0011 declares Tokio's I/O features directly,
limits constructed diff text to the renderer's 4 MiB budget plus one UTF-8
character, and syncs each generation directory once before publication.
The patch contexts were checked forward and reverse against both the authored
baseline and mirror. All 73 recorded historical migration paths have identical
Git blob IDs between those two commits. The no-build patch check now includes
the production instruction inventory/surface, runtime isolation and memory
baseline checks, without allocating an unused Cargo target cache. Source
verification also checks direct Tokio I/O features and fails if the tool
runtime trait contract cannot be located. The new Python and Rust test cases
remain to be run as part of complete-checkout validation.
