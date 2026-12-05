# Codex fork patch queue

This directory is the release workspace’s maintained patch series. The source
checkout stays pristine; upstream Rust, TUI, protocol, configuration, prompt,
memory, and goal changes are represented only by the unified patches listed in
`series`. Release scripts, inventories, and validation helpers are maintained in
the protected overlay.

The series is applied in this order and each patch depends on the previous one:

| Patch | Responsibility |
| --- | --- |
| `0001` | Typed instruction override configuration, native-key compatibility aliases, inventory plumbing, and per-configuration resolution state. |
| `0002` | Immutable instruction snapshot loading through core/session, world-state, tool descriptions, permissions, review, and agent execution paths. |
| `0003` | App-owned versioned memory snapshots outside memory roots, durable atomic writers, migration hardening, v1/v2 isolation, and exact `input_watermark` completion binding. |
| `0004` | Project-scoped Markdown goals under `$CODEX_HOME/.goals/<project>`, filesystem-RPC wrappers, secure metadata/path checks, and the seven-action `/goal` menu. |
| `0005` | Project-scoped `.prompt/<project>` storage with New/Select/Delete/Save recent actions, description-aware selector rows, draft-only prompt insertion, `/prompt` compatibility, `/init` instruction resolution, and current TUI composer coverage. |
| `0006` | Current Bazel module and compiler-compatibility edits that remain absent from the supplied source tree. |
| `0007` | Pins the Buck2 `allocative`/Starlark packages to one nightly-compatible upstream revision, including the matching `hashbrown` API. |
| `0008` | Constrains `rama-error` to the `0.3.0-alpha.4` API generation used by the network proxy's other Rama crates when the disposable lock is regenerated. |
| `0009` | Refreshes instruction-override catalog constructors with upstream protocol defaults so newly added message fields remain preserved. |
| `0010` | Corrects memory-writer path and error types, checks corrupt-manifest recovery, and raises library recursion limits for nightly Rust. |
| `0011` | Bounds memory snapshot reads, avoids baseline I/O for unchanged files, uses crash-released locks, and makes generation recovery deterministic. |
| `0012` | Makes UI plugin IPC frame types explicit in production, transport tests, and the plugin helper fixture. |
| `0013` | Uses the workspace AWS-LC TLS provider for the TCP tunnel and shares the production client builder with its HTTP/2 and QUIC tests. |
| `0014` | Completes the sample Config initializer, raises app-server, queue, Guardian V2 and message-board host library recursion limits, and restricts a snapshot accessor to tests. |
| `0015` | Typed native inference configuration, validated capacity relationships, user/managed scope, and Rust-generated schema defaults. |
| `0016` | Resolves inference policy into the runtime Config and sample initializer, with strict-config load coverage. |
| `0017` | Shares configured admission across sessions and detached work, with weighted FIFO fairness, reserved slots, congestion-aware opt-in priority and cancellation/stream lifecycle tests. |
| `0018` | Creates project goal files through a bounded, exclusive host RPC; Unix staged publication and file/directory synchronization, Windows exclusive creation with file flush, and bounded picker reads. |
| `0019` | Shares bounded, no-follow reads, safe directory creation, exclusive creation and file-only removal across the goal and prompt pickers. |
| `0020` | Bounds host directory enumeration to 512 entries using Unix descriptors and Windows directory handles; rejects oversized listings before returning results. |
| `0021` | Opens picker action menus without filesystem I/O, retains compact validated summaries, and isolates unavailable files. |

The protected Bazel overlay restores the release Starlark archive rule and
hermetic `dsymutil` shim before a Bazel reconciliation. `release-bins.txt` and
`bazel/release/BUILD.bazel` are checked as one contract containing every
discovered non-Windows Cargo binary; only the two Windows sandbox packages are
excluded.

Patches `0007` through `0021` are applied only to the disposable patched checkout. The registry
`allocative` 0.3.6 source emits both `Allocative for Infallible` and
`Allocative for !` on nightly, while current Rust treats `Infallible` as the
never type alias. The selected Buck2 revision
`84921dd4e8412c984e8acbf159fcfceddb25325c` contains the never-type compatibility
fix, removes the trait-level `rustc_trivial_field_reads` attribute rejected by
current nightly Rust, and retains allocative's `bumpalo` 3.20.3 floor, matching
the workspace's `bumpalo` 3.20.3 requirement. Its workspace macro dependencies
also preserve the required package versions, so the disposable checkout
regenerates its lockfile from the complete patched graph. The same revision carries
Starlark's `hashbrown` 0.17 pins, which keep its `HashTable` types compatible
with allocative's implementations. The release workflow can retain its nightly
default without editing the unpatched source checkout. Patch `0008` keeps the
pre-release Rama crates on one API generation: without the exact `rama-error`
constraint, Cargo may select stable `rama-error` 0.3.0 for the alpha.4
`rama-core`, which does not export the `OpaqueError` API that alpha.4 expects.
Patch `0009` uses `Default` struct update syntax for approval and permission
catalogs so upstream-added textual message fields remain initialized without
discarding their defaults.
Patch `0010` preserves the durable writer's borrowed-path and `io::Result`
contract, converts errors at the `anyhow::Result` workspace boundary, and
reports failed quarantine of corrupt manifests rather than discarding the
error. The library recursion limits are 512 for core, 256 for memory-write,
and 256 for the MCP extension. These are compiler query limits, not a change
to the runtime behavior, dependency graph, or release job budget.

Patch `0011` separates the previous valid generation from quarantined
corrupt manifests, uses a persistent OS-backed lock, and checks changed or
deleted baseline content against its recorded size and digest. Unchanged
files no longer require a second baseline-file read. Diff text is bounded
while it is built, without losing the list of changes, and Tokio I/O features
are declared directly. Each generation directory is synced once before
publication. Baseline copies use private permissions independently of the
source file's recorded mode.
The old sentinel lock file is reused as a persistent lock inode; do not run
mixed old and new binaries against the same snapshot store during upgrade.
An old interrupted generation stored under the ambiguous legacy
`.corrupt-*` prefix is discarded as a baseline rather than restored;
memory source files are not changed and will be reconsidered.

Patch `0012` removes ambiguous `.into()` conversions at concrete
length-delimited IPC sinks. Tokio-util 0.7.20 added support for additional
frame input types, and the release lockfile regeneration can select this
newer version. The reported E0282 is resolved by explicitly using the
existing `tokio_util::bytes::Bytes` type. The readiness handshake uses
`Bytes::from_static`, and serialized packets use `Bytes::from(Vec<u8>)`.
No wire format, queue capacity, sandbox policy, or dependency version is
changed. Patch `0013` selects the workspace's already enabled AWS-LC
Rustls provider rather than the deprecated Ring provider. Native trust roots,
certificate checks, protocol configuration, and dependency features are
preserved. Existing HTTP/2 and QUIC tests use the shared production TLS
client builder.

## TUI build integrity

Patches 0004 and 0005 use the app-server filesystem RPC boundary with explicit
error conversion, reusable selection callbacks, and the existing TUI Core
facade. The prompt command has an explicit task-availability match arm.
The release source check detects truncated prompt modules before compilation;
the Rust validator checks the TUI and the newly guarded library roots.

Cargo owns its compiler output paths and filenames. The release Rust flag
validator rejects ambient `-o`, `--out-dir` and `-Cextra-filename` overrides.
The existing sccache integration and release optimization profile are unchanged.

## Inference scheduling and priority

Configure the native tables in the base Codex home configuration
(`$CODEX_HOME/config.toml`, normally `~/.codex/config.toml`).
See [inference.example.toml](inference.example.toml):

```toml
[inference]
enabled = true
max_in_flight = 8
reserved_interactive = 2
background_limit = 2
queue_limit = 128
congestion_threshold_ms = 250

[inference.adaptive_priority]
enabled = false
```

All keys are optional. The example shows the defaults. Explicit values are
validated before runtime startup, including capacity relationships:

| Key | Valid values |
| --- | --- |
| `inference.enabled` | Boolean |
| `inference.max_in_flight` | 3–128 |
| `inference.reserved_interactive` | 1 through max_in_flight minus 1 |
| `inference.background_limit` | 1 through unreserved capacity |
| `inference.queue_limit` | 1–4096 per lane |
| `inference.congestion_threshold_ms` | 1–60000 |
| `inference.adaptive_priority.enabled` | Boolean; opt-in |

Omitted reserved/background defaults shrink if the total/shared capacity
is smaller. Invalid explicit values, invalid types, unknown keys and
invalid capacity relationships are rejected, not silently clamped.

The base user config and normal system/managed config layers own this policy.
Project configs, profile-v2 files and ordinary session overrides cannot set
inference policy. A thread cannot change the runtime's global capacity or opt
into premium charges. Restart Codex to apply edits. The thread manager
captures the validated startup policy and shares one admission domain with
sessions, delegates and detached memory work. Multiple live managers for the
same resolved Codex home share it within the process; independent embedded
homes are isolated. No environment-variable configuration is used.

Separate interactive, agent and background FIFO lanes use weighted admission
(4:2:1), with reserved interactive slots and bounded background concurrency.
Each eligible nonempty lane gets an opportunity within a cycle when existing
requests finish or cancel. Guardian review and connection-only prewarming
remain exempt to avoid blocking dependency-critical operations. The durable
user-message queue is unchanged. Admission is held across HTTP/WebSocket
fallback and released on raw terminal events, error, EOF or drop, before
downstream settlement. Queued steering reclaims stale requests.

Congestion means the shared capacity is occupied or local wait exceeds the
configured threshold. Adaptive priority requires explicitly enabling
`[inference.adaptive_priority]` with `enabled = true`, managed Fast Mode,
and existing OpenAI provider/model tier support. The first eligible decision
is pinned for the turn; unset/default tiers may then be promoted to priority,
while explicitly selected nonstandard tiers are preserved. Detached memory
extraction does not inherit premium tiers while scheduling is active.
Memory consolidation retains its own configured tier. No reasoning-effort
reduction, model substitution or provider rate-limit bypass is performed.
The provider remains responsible for authorization, billing and scheduling;
priority service does not guarantee faster upstream responses.

Set `[inference].enabled = false` and restart to disable local admission and
adaptive escalation. Set only `[inference.adaptive_priority].enabled = false`
to retain local fairness without automatic premium routing.

The Rust schema generator derives the tables and their scalar defaults from
the typed runtime policy. The release build generates `config.schema.json`
and the commented `.mcr/COMPLETED/config.toml` from the patched source.
The Rust validation runner regenerates the disposable checkout fixture before
running schema tests, then compares it against independent derivation.
The authoring tree is not modified. A direct test run on a patched source
tree that has not been through the generator still needs the schema fixture
to be regenerated by the trusted Rust tool.

## Patch application and validation

The queue was refreshed for upstream mirror
`0192da5b9ba0973d6582a93de1a396e46d449cc4` (December 4, 2026).
The review and permissions hunks preserve upstream-adjacent changes, filesystem
RPC wrappers use qualified protocol types to avoid duplicate imports, and the
Buck2 dependency pins no longer depend on the exact crossterm revision.
Patch `0006` no longer modifies the removed cloud-tasks library.

Do not apply individual patches in isolation. A disposable archive of the
upstream commit must pass strict zero-fuzz checks for every entry:

```sh
git apply --check --whitespace=error debian/patches/<patch>
git apply --whitespace=error debian/patches/<patch>
git apply --reverse --check --whitespace=error debian/patches/<patch>
```

To check the whole ordered queue against the fetched upstream mirror without
switching the authored branch, pin the base and run the actual Git-index and
release source checks:

```sh
mirror_sha="$(git rev-parse --verify 'gitlab/mcr/main^{commit}')"
RELEASE_PATCH_TEST_BASE_REF="$mirror_sha" python3 -B scripts/release/test_release_patches.py
./scripts/release/check_release_patches.sh "$mirror_sha"
```

A missing explicit ref fails rather than falling back to HEAD. On the target
host, the same base can be used for Rust validation, using the release's
nightly selection and bounded Cargo concurrency:

```sh
RELEASE_BASE_REF="$mirror_sha" RELEASE_RUST_TOOLCHAIN=nightly \
  RELEASE_JOBS=2 ./scripts/release/validate-rust.sh
```

For a focused release-profile type check of the affected packages and their
test-only targets before the full release build, use the same pinned base and
the disk-backed validation cache (override this cache path if necessary):

```sh
RELEASE_BASE_REF="$mirror_sha" RELEASE_RUST_TOOLCHAIN=nightly \
  CARGO_BUILD_JOBS=2 \
  CARGO_TARGET_DIR=/pool/cache/mcramer/codex/rust-validation-target \
  ./scripts/release/run_in_reconciled_worktree.sh cargo check \
    --manifest-path codex-rs/Cargo.toml --release --all-targets \
    -p codex-code-mode-runtime -p codex-plugin-host -p codex-tcp-tunnel
```

This checks types without release linking, although native dependency build
scripts still run. The full validator also checks and tests those packages.
The production build remains unchanged and is not preceded by a redundant
Cargo check.

The generic reconciled command runner defaults to HEAD for CI and accepts
`RELEASE_BASE_REF` explicitly. Both `make verify` and `make test` accept
`RELEASE_TEST_BASE_REF`; the former passes it to the disposable-index patch
suite, and the latter to the reconciled Rust test checkout. HEAD remains the
default for shallow CI checkouts. An explicit `RELEASE_PATCH_TEST_BASE_REF`
still overrides the patch-only verification base. Rust tests use
`RELEASE_TOOLCHAIN` and `RELEASE_CARGO_JOBS` from the Makefile.

To verify and test against the intended immutable merge base without
silently checking a different upstream tree, select the same revision:

```sh
make verify RELEASE_TEST_BASE_REF="$mirror_sha"
make test RELEASE_TEST_BASE_REF="$mirror_sha"
RELEASE_BASE_REF="$mirror_sha" RELEASE_JOBS=2 ./scripts/release/validate-rust.sh
```

These entry points exercise different verification layers; the full Rust
validator remains necessary for merge readiness. After manually integrating
the mirror and the work branch into mcr/main, run the release build on the
target host.

The release build scripts validate, delete, and recreate the fixed release
checkout for each Makefile build, then apply this series, validate the inventory,
export completed instruction content, run source contracts and memory SQL checks,
and only then proceed to schema or compiler steps. Before export, the invoking source repository's
`.mcr/COMPLETED/` directory is force-recreated so stale output cannot survive.
The completed export is written to:

```
${REPO_ROOT}/.mcr/COMPLETED/config-instructions/
${REPO_ROOT}/.mcr/COMPLETED/config.schema.json
${REPO_ROOT}/.mcr/COMPLETED/config.toml
```

The destination worktree must be on the authored branch. Release writers verify
the actual branch and protected output path before creating or replacing output;
mirror worktrees are refused even when passed through an output override or a
symlink. Completed output is never published in a detached build worktree.
The commented `config.toml` is generated from the regenerated schema and patched
instruction inventory, so it includes the settings supported by that build.

The instruction bytes are read from the patched `${CHECKOUT_DIR}`; only the
completed output is published into the unpatched repository that ran `make`.
The disposable checkout's `codex-rs/Cargo.lock` is removed before Cargo
metadata is refreshed once without `--locked` after the optional version
override. Cargo reuses cached registry and Git data and downloads only inputs
that are missing from the persistent cache. The generated `Cargo.lock` remains
inside the disposable checkout; the active source checkout is never modified,
and the next Makefile build starts from a newly recreated release checkout.

The no-build validation suite uses strict patch application, source contracts,
Python/SQLite checks, inventory/export tests, and fake pipeline fixtures; it does
not claim a Rust or Bazel release result. The production `make build` workflow
remains the full release workflow and reaches schema generation and compilation
only after the completed export and source contracts. A target release host
must perform its own approved Rust/Bazel build after reviewing the patches.

## Instruction resolution and export

The machine-readable registry is
[`scripts/release/instruction_inventory.json`](../../scripts/release/instruction_inventory.json).
It has 85 configurable override assets, two native configuration bindings, two
dynamic bindings (qualified tool descriptions and inline selector strings), 57
static registered model-facing surfaces, and explicit scanner exclusions for
non-instruction assets. Every
entry records its canonical selector, aliases, actual dotted configuration key,
binding/source kind, informational source identity, role, override permission,
export policy, and destination. Source identity is not compared against upstream
content during synchronization.

Native keys retain their native namespaces:

- `model_instructions_file` is the top-level native key.
- `features.multi_agent_v2.subagent_developer_instructions` is the native
  multi-agent feature key.
- `[instruction_overrides]` is the selector table and is not a replacement for
  either native table.
- `[instruction_overrides.inline]` accepts canonical selector strings; its
  file-backed counterpart wins when both specify the same selector.

The runtime snapshot resolves text once per session/configuration with the
required precedence: executable safety enforcement, explicit selector file,
explicit selector inline text, role-specific custom file, bundled canonical
source, then the existing inline default. Invalid explicit files fail closed;
there is no silent fallback. `scripts/release/export_config_instructions.py`
consumes the validated registry and preserves source bytes, permissions, empty
files, line endings, and final-newline state. It rejects traversal, absolute or
symlinked paths, missing required custom files, duplicate selectors/destinations,
and size/growth violations. `manifest.json` contains source and patch identities,
byte lengths, modes, operator-authored/placeholder state, and exclusion reasons.
The exporter does not calculate or require content hashes. Every materialized
instruction file is the exact bytes of its canonical prompt file or its resolved
static Rust instruction value, including whitespace, line endings, empty content,
and final-newline state. Static `source_reference_only` entries are resolved by
their registered constant symbol; dynamic constructors remain metadata-only and
are never replaced with fabricated prompt text. `INDEX.md` states that `.mcr`
is build/audit output and is never read by runtime Codex.

## Memory and goal storage

Patch `0018` retains the seven goal picker actions and Markdown format. New
goals use `fs/createFile` rather than the overwrite-capable `fs/writeFile`.
The app-server local host filesystem is the only supported backend; an older
remote app-server or an unsupported backend must return an error, never fall
back to replacement. The parent must already exist and paths containing
symlinks/reparse points are rejected. Unix publishes fully written files with
no-replace hard links, synchronizes the file and containing directory, and
ignores only reserved UUID-shaped staging names when listing goals. Filesystems
without hard-link support fail rather than weaken the guarantees. Windows uses
exclusive creation, denies sharing during write/flush, and removes an incomplete
file by handle on ordinary I/O failure; it does not promise atomic visibility
after an abrupt power loss. Creation counts directory entries without decoding
every stored goal. The entry-count preflight is not a transactional quota.

Patch `0019` extends the same create-only operation to saved prompts under
`$CODEX_HOME/.prompt/<project>/`. The two pickers share a 1 MiB decoded-file
limit, enforced against the opened regular file both before allocation and
during reading, plus no-follow directory creation and nonrecursive file-only
removal. Goal metadata must match the current project. Existing general
filesystem RPCs retain their original semantics for attachments, feedback,
and unrelated consumers.

Patch `0020` adds `fs/listBoundedDirectory`, limiting examined entries to
512 on the host. Unix enumerates opened directory descriptors; Windows
uses no-reparse directory handles and fixed-size record buffers. Non-Unicode
names are counted but not lossily converted into actionable filenames.
Listing fails rather than returning a partial result when the limit is
exceeded. Older app-servers must support all five persistent storage RPCs;
the TUI does not fall back to permissive filesystem operations. The
creation capacity check is still a preflight, not a transactional quota.
The Unix deletion primitive does not provide an identity compare-and-delete
operation for a racing replacement, but it never follows a symlink target
or recursively removes a directory.

Patch `0021` makes the top-level `/goal` and `/prompt` menus independent
of saved-file I/O; the available-count labels are removed from those menus.
Select/Delete enumerate and validate saved files one at a time, retaining
only display summaries rather than instruction/prompt bodies. Invalid,
unreadable, or non-regular Markdown entries are displayed as unavailable,
without disabling the remaining entries. Unrelated non-Markdown entries are
not shown but still count toward the host directory limit. Selection
re-reads and validates the current file, not stale cached contents.

Cargo release builds, `make test`, and `scripts/release/validate-rust.sh` now run
`scripts/release/refresh_app_server_schema.py` in the detached checkout before
compiling protocol consumers. The helper uses the pinned Rust launcher and the
upstream schema-writer test for stable and experimental modes, honors the
configured Cargo compiler job limit, stages both exports before installation,
and preserves unchanged file timestamps within the reconciled checkout. The
Bazel overlay follows the mirror's on-demand schema generator and embeds the
cacheable generated bundles. The validation script additionally runs protocol
fixture comparisons and targeted filesystem and app-server RPC regressions.
Generated artifacts remain unmodified in the authoring checkout.

Memory roots remain user-content directories. Patch `0003` removes the memory
subsystem’s Git baseline repository, Git objects, Git commands, submodules, and
automatic `.git` creation. `codex-rs/memories/write/src/snapshot_store.rs`
maintains versioned manifests and bounded regular-file snapshots under
`$CODEX_HOME/.codex-memory-baselines/<version>/<root-id>/`, with deterministic
add/modify/delete/mode diffs, locks outside memory roots, temporary generation
replacement, recovery, and durable reset. Existing unrelated `.git` directories
are preserved as user content. The state SQL hardening and tests cover migration
chains, ownership, retries, timestamps, NULL/overflow normalization, and the
completion predicate’s exact claimed `input_watermark` in both output paths.

Patch `0004` stores Markdown goals below
`$CODEX_HOME/.goals/<canonical-project>/`. The project name is derived from the
canonical current root; goal files carry bounded JSON metadata in a Markdown
comment and preserve the instruction body. Directory entries are revalidated
through the directory listing and the bounded/no-follow storage RPCs before
read/delete.
The bare `/goal` composer offers exactly `New goal`, `Select goal`, `Delete goal`,
`Resume recent goal`, `Edit recent goal`, `Save recent goal`, and `Clear recent
goal`. Existing `/goal <instructions>`, `/goal resume`, `/goal clear`, pause,
and edit transitions remain available.

See [`VALIDATION.md`](VALIDATION.md) for the checks actually run and the checks
intentionally omitted, and [`INSTRUCTION_KEYS.md`](INSTRUCTION_KEYS.md) for the
exported registry view.
