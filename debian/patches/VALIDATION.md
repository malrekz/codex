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

## December 4, 2026: plugin IPC compilation failure and TLS deprecation

The new authored baseline was `1d108d8157bc84d349465aa491df9fecd4c0a569`
(the prior work merged into mcr/main); the upstream target remains
`0192da5b9ba0973d6582a93de1a396e46d449cc4`.
The supplied codex.log reports one E0282 in the UI plugin READY send and a
Rustls Ring provider deprecation in tcp-tunnel. Tokio-util 0.7.20 introduced
additional length-delimited frame input types, which explains the ambiguity
if selected by the unlocked resolver; the log does not identify its exact
resolved version.

Patch 0012 fixes all concrete framed plugin writers, including the test
helper, with explicit Bytes payloads and extends the existing wire-format
test. Patch 0013 uses the already enabled AWS-LC provider and the production
TLS builder in the existing HTTP/2 and QUIC tests. No Cargo dependency pin,
manifest, lockfile, release optimization setting, or parallelism is changed.

Validation performed:
- Retrieved all five affected files at both immutable base revisions and
  checked exact forward and reverse hunk contexts with expected resulting
  contents. The earlier eleven patches do not touch these targets.
- Verified that the two local patch files have the same SHA-256 hashes as
  the committed GitLab blobs; actual Git strict index/worktree apply and
  reversal passed on five hunk-context fixtures for each base's offsets,
  restoring the original Git index tree. Unchanged regions of the fixtures
  were padding, not a complete checkout.
- The previous authored base and new merged main have identical codex-rs
  tree and MODULE.bazel blob IDs. The upstream mirror SHA did not change.

The complete release-patch integration suite now has a focused IPC/TLS
regression that also protects the original framing and dependency manifests.
The Rust validation script explicitly checks and tests the three affected
packages. Full source-checkout application, Rust compilation, Rust tests,
TLS/QUIC negotiation and final release linking still require the target host.

## December 5, 2026: compilation diagnostics and inference admission

Authored base: `184c173bd1248747ae1f7489bee39a6c1df8f4b8`.
Upstream mirror: `0192da5b9ba0973d6582a93de1a396e46d449cc4`.
The supplied codex-errors.log and codex-warning.log report the missing
instruction_overrides initializer in thread-manager-sample, app-server and
queue library recursion limits, and the unused snapshot store_path accessor.
Patch 0014 fixes those diagnostics; patches 0015 and 0016 implement inference
admission, congestion-aware opt-in priority, and queued steering cancellation.

Exact forward/reverse hunk contexts for the three new patches were checked
against the two pinned source revisions, including preceding patches where
needed. The source contract and disposable-index regression now cover the
new recursion roots and inference wiring, and the Rust validator explicitly
checks the sample, app-server and queue extension. Six focused Rust tests
cover reservation, fairness, bounded admission, adaptive tier selection,
queued steering cancellation and raw stream permit lifecycle. They are
added test cases, not executed results.

Full-tree Git-index integration, Rust compilation/testing, live multi-agent
and provider behavior, and load/latency measurement remain target-host
obligations. No successful Rust build or throughput improvement is claimed.
No dependency pins, lockfiles, generated schemas or build parallelism were
changed by these three new patches.

## Continuation: native inference configuration

The former environment-variable scheduler patches have been superseded by
the consolidated ordered 0015 (typed inference config and schema), 0016
(resolved runtime Config), and 0017 (shared configured scheduling).
The base user/system/managed configuration owns one live admission domain
per resolved Codex home in the process. Project/profile/session inference
overrides are rejected by the normal layer loader. Runtime settings are
captured at startup and require restart. The thread-manager sample, session
clients, delegates and detached memory clients are wired into the policy.

The replacement patch contexts were checked forward and reverse against
the two pinned source revisions, after preceding patches where needed.
The consolidated overlapping sections were checked to reproduce the exact
sequential results. Added tests cover defaults, partial tables, malformed
values, capacity relationships, layer ownership, strict configuration load,
schema-default equivalence, shared runtime policy, disabled/default
routing and early cancellation. Release regression coverage checks the
native source wiring, generated TOML example and absence of scheduler
environment lookup. These new test cases are not executed results.

The release build already regenerates the schema with the trusted Rust
generator and then emits the completed TOML. The Rust validator now
regenerates the disposable checkout fixture before tests, while retaining
the later independent derivation comparison. No generated schema output
was fabricated or committed. Full-tree strict Git-index application, Rust
compilation, schema generation, Python/Rust test execution and provider
runtime/load testing remain target-host obligations.

## December 5, 2026: 0.174.0 TUI compilation failure

Authored base: `5cd797813861c82bcb5906aec8104663c10320ee`.
Mirror base: `0192da5b9ba0973d6582a93de1a396e46d449cc4`.
The supplied fan.log reports an unclosed ChatWidget impl in prompt_menu.rs,
two future-incompatible recursion overflows in guardian-v2 and the
agent-message-board host, and a nonfatal extra-filename/-o warning.

The owning prompt patch now closes both prompt modules. Adjacent source
review found and corrected non-reusable callback captures, RPC error type
mismatches, the undeclared direct Core import in title code, a missing
exhaustive Prompt match arm, and duplicate dispatch matching. The two
library roots declare the compiler-recommended recursion limit of 256.
Source-level guards and regression tests protect the module endings, callback
reuse, goal path validation and Cargo-managed output naming. Exact changed
hunk contexts were checked forward and reverse at both pinned revisions.
The new Rust tests and full release suite are not executed results.

The release flags do not themselves set a rustc output path or extra filename.
Ambient output-name/path overrides are now rejected. The log does not include
the complete rustc/sccache invocation, so the precise origin of that nonfatal
warning cannot be verified; sccache and optimization settings are preserved.
Full Rust compilation, full-tree Git-index validation and regression test
execution remain target-host obligations.

## Continuation: shared persistent goal and prompt storage

Authored task baseline: `251c1188a1dc1ff31fafce38929ac2852f9fa857`.
Upstream mirror: `0192da5b9ba0973d6582a93de1a396e46d449cc4`.
Patch 0019 applies the exclusive creation operation from 0018 to prompts as
well as goals and adds explicit bounded-read, no-follow directory creation,
and file-only deletion RPCs. The existing general filesystem operations are
preserved. Exact forward and reverse hunk contexts were checked for all
14 sections at both source revisions after the preceding owning patches.
The schema staging validator requires all four storage RPCs and both schema
bundles. The release Rust validator selects the new RPC regression and the
existing bounded-reader tests; the disposable-index regression protects
picker routing and nonrecursive removal. These are added tests, not executed
results. Full Git apply, Rust compilation, protocol schema generation,
Cargo/Bazel builds, and runtime tests remain target-host obligations.

## Continuation: bounded directory enumeration and lightweight pickers

Authored task baseline: `251c1188a1dc1ff31fafce38929ac2852f9fa857`.
Upstream mirror: `0192da5b9ba0973d6582a93de1a396e46d449cc4`.
Patch 0020 adds the fifth storage RPC, a bounded no-follow directory listing.
Patch 0021 uses compact summaries and defers saved-file I/O until selection
or deletion is requested. Top-level available-count labels are intentionally
removed. Malformed files are isolated as disabled rows. The strict patch
integration suite now checks all five RPC routes, the host limit, and the
absence of full bodies in picker summaries. Added RPC tests cover the exact
512-entry boundary and overflow, non-Unicode names on Linux, and no-follow
symlink behavior; Windows-specific tests cover record parsing and reparse
classification. The Rust validator includes the new RPC regression.
Exact forward and reverse contexts were checked for all 14 sections of
0020 and all eight sections of 0021 against both source revisions after
preceding patches. This is source-level validation, not an executed build.
The Windows tests require a Windows runner; full Git apply, Rust compilation,
protocol generation, Cargo/Bazel builds, and regression execution remain
pending. No measured latency or memory benchmark is claimed.

## December 5, 2026: promoted upstream instruction inventory

Promoted main: `215ca1298b2b24b1af8f6c575efe9dabc1853a48`.
The supplied fails log confirms all 17 locally selected patches applied and
instruction generator validation passed; the surface scanner then rejected
two environment-ID parameter descriptions and one transcript component ID.
Rust compilation had not begun. The promoted codex-rs tree ID matches the
previously pinned upstream mirror `0192da5b9ba0973d6582a93de1a396e46d449cc4`.
The work branch's original task baseline is retained. The immutable promotion
and work diffs have no overlapping changed paths.

The two real model-facing parameter descriptions are registered static,
source-backed constants with no override binding. TRANSCRIPT_MESSAGE is
classified only at its source path and symbol as truncation metadata. No
scanner rules or release gate have been weakened. Packaging verification runs
the fixture regressions; full-source scanning remains in the patched checkout.

An isolated Python reproduction using the unchanged scanner (SHA-256
verified against GitLab), exact upstream declaration fixtures and the relevant
registry entries reproduced the three original findings, passed with the
corrected inventory, and continued to reject a neighboring unregistered
constant. The fixture did not use the report writer or a complete checkout.
The full inventory, full Git patch integration, Rust compilation, generated
schema artifacts, and release build remain to be verified on the target host.

## December 5, 2026: Core runtime API and preemption initializer repair

Baseline: `d9c8980b4be314027c606b1b735005e1d27d06b0` (merged upstream and
previous work). The supplied compile log reports six Rust errors in core:
E0050/E0053/two E0308 in the tool instruction adapter and two E0063 in
sampling results. Patch 0002 matches the current two-parameter Code Mode
cache API and borrowed hook invocation returning ToolPayload. It preserves
cache invalidation rather than delegating potentially shared description
caches. Patch 0017 sets worker_self_stop to false in both admission-preempted
follow-up results, preserving cancellation and mailbox semantics. Patch 0009
still applies to the corrected adapter. Exact forward/reverse contexts were
checked against the pinned source; no new dependencies or build flags changed.
The existing pre-compilation Rust source contract now compares the two
runtime signatures and checks both admission-preemption initializers. The
existing full-queue scheduler regression checks these guards and injects
stale signatures and omitted fields to ensure rejection. Rust compilation,
full disposable-index queue execution, and runtime tests remain pending.

## Continuation: complete ordered patch-context audit

Pinned main baseline: `d9c8980b4be314027c606b1b735005e1d27d06b0`.
Audited work revision: `67dcd101516eaac4469b31087cbca0be02ad6c5e`.
All 21 patches were inspected against their original source paths at this
revision. Exact ordered forward/reverse hunk contexts and declared line counts
were checked for 198 file sections across 136 distinct paths, including the
no-final-newline schema hunk and repeated memory-test contexts (resolved by
the recorded positions). Every checked transformation reversed to its
original input. This was an in-memory text-context audit using connector
reads, not execution of Git's complete patch-queue test or a compiler.

Eight focused local Python tests exercised the exact new signature and
preemption guards on reduced source fixtures: valid signatures, renamed
parameters, stale cache arity, stale hook borrow and return type, omission
of worker_self_stop in each of the two preemption paths, and incorrect
worker-self-stop semantics. All eight passed. The full disposable-index
integration tests remain to be executed against a real checkout.

Makefile verification now forwards the same selectable base as make test,
while preserving HEAD as the CI default and the explicit patch-only override.
Added dry-run regression coverage for default, pinned, and override cases.
No runtime code, patch ordering, dependency pins, or release optimization
settings are changed in this validation increment. Complete Cargo/Bazel
builds, schema generation, and runtime tests remain unverified.
