# Codex fork patch queue

## Scope and provenance

This queue is rebased onto the supplied initial Git commit
`412c08167463859de2721bbf52e28fd3566315f4`, not a newly downloaded upstream tree.
The archive is described by its operator as the 0.159.0 source; its actual
`codex-rs/Cargo.toml` workspace version is `0.0.0`, and its toolchain pin is
`1.95.0`. Release version stamping remains an explicit temporary-checkout operation.
The original seven patches were checked against this commit: six did not apply;
the recursion-limit patch did. No release binary is included or represented as built.

Only protected overlay files are changed in the distributed checkout. Rust,
upstream manifests, and the config schema are UNPATCHED there. The source changes
are exclusively in this ordered six-patch series. Patches are dependent; do not
apply them independently or cherry-pick only selected surfaces. `git apply` uses
normal context, no fuzz/three-way fallback, and rejects whitespace errors.

| Series entry | Responsibility |
|---|---|
| 0001 | Typed file selectors, immutable snapshots, sparse model-catalog selection, schema fixture, tests. |
| 0002 | Bounded executor filesystem loading; core/session, permission, review, and tool-runtime integration. |
| 0003 | Independent memory migration ledger, saturating usage, monotonic lease/recency, ownership/watermark checks, v1/v2 steering. |
| 0004 | Goal continuation/budget/objective steering selection, preserving control state and limits. |
| 0005 | `/prompt` composer picker and `/init` selection on the current TUI. |
| 0006 | Current compiler compatibility, CLI recursion limit, and Bazel module alignment. |

The old 0001/0002 are replaced, not mechanically carried forward. Their old
model-catalog, collaboration-mode and world-state integrations would regress the
new source architecture. Old 0003 maps to 0005; old 0011 maps to current native
root-agent hint configuration plus catalog role text. Old 0004 and 0010 are folded
into current compatibility hunks (the goal recursion limit accompanies 0004).
Obsolete MCP update-return changes and old response-debug-context destructuring
were not restored. Old 0012's helper BUILD/Starlark files are maintained directly
under protected `bazel/`, while its MODULE changes remain a patch.

## Apply and verify without editing the source checkout

From the distributed repository root:

```sh
export RELEASE_CACHE_ROOT="/pool/cache/${USER}/codex-release"
scripts/release/check_release_patches.sh HEAD
python3 scripts/release/rust_toolchain.py --check --check-linker
scripts/release/validate-rust.sh
```

The patch command checks ordered applicability, source contracts and SQLite
statements in a disposable Git worktree. It does NOT compile Rust. The launcher
check validates the installed toolchain binaries and links small C/Rust probes,
without installing anything or executing the probe binaries.
The validation script requires Rustup and the pinned toolchain, first checks the
locked allocative dependency, then runs locked GNU-target workspace checks and tests,
checks the schema against Rust derivation, and builds/runs `codex --version` in a
disposable checkout. It fails rather than claiming success when prerequisites or
checks fail. Network access or populated dependency caches, native build tools,
and the upstream V8/native dependency requirements are necessary.

To build the full GNU release bundle using the current release manifest:

```sh
make build COMP=cargo VERSION=0.159.0 \
  RELEASE_BASE_REF=mcr/main \
  RELEASE_CACHE_ROOT="/pool/cache/${USER}/codex-release" \
  RELEASE_BUILD_ROOT="/pool/build/${USER}/codex-release"
```

`COMP=both` also invokes Bazel; `COMP=bazel` selects Bazel artifacts. Release Cargo
commands require the exact stable pin in `codex-rs/rust-toolchain.toml` (1.95.0 in
this snapshot). `RELEASE_TOOLCHAIN`, `RELEASE_RUST_TOOLCHAIN` and `--toolchain` must
match that version, optionally qualified with `-x86_64-unknown-linux-gnu`. Floating
`nightly`/`stable`, dated nightlies and other versions fail; there is no fallback or
automatic toolchain installation. The legacy `--rustc-threads` option is accepted
but no nightly-only `-Zthreads` flag is emitted on the supported stable compiler. The default CPU is `x86-64`, not a newer
host-specific microarchitecture. The only supported release triple is
`x86_64-unknown-linux-gnu`; Bazel build/cquery explicitly select `//:local_linux`.
The release manifest has 17 executables from 16 packages, including current
network-proxy and voice-host. The removed MCP-server executable is not resurrected.
Obsolete `just mcp-server-run` and `just write-app-server-schema` recipes were
removed rather than redirecting them to different protocols. Current native CLI
schema export commands remain untouched.

## Optimized GNU release linking

The release default is opt-level 3, ThinLTO, one codegen unit, no incremental
compilation, and no debug information. These are Cargo profile settings, not
blanket `-Clto` flags applied to every host tool/proc macro. One codegen unit
prioritizes generated-code optimization over parallel compilation; it does not
promise a measured runtime speedup. `RELEASE_CARGO_CODEGEN_UNITS=4` restores the
previous throughput tradeoff. Job limits remain explicit to avoid exhausting
memory on large Rust/V8 builds. No panic, unwinding, sandbox, approval, or runtime
memory behavior is changed.

`scripts/release/linux_linker.py` selects installed executables only:

| Cargo setting | Driver / ELF linker |
|---|---|
| `RELEASE_LINKER=auto` (default) | Clang + mold, else Clang + LLD, else the system driver/linker. |
| `RELEASE_LINKER=mold` | Clang + mold; missing/broken tools are errors. |
| `RELEASE_LINKER=lld` | Clang + LLD; missing/broken tools are errors. |
| `RELEASE_LINKER=system` | Clang if installed, otherwise cc/gcc; its system linker. |

Clang and the ELF linker are different parts of the link invocation. Mold and
LLD are alternatives, not chained together. `RELEASE_CLANG` and
`RELEASE_LINKER_PATH` optionally select absolute installed executables. The latter
requires explicit `mold` or `lld`. Otherwise safe absolute PATH directories are
searched, including Debian's numeric-suffixed LLVM tools. Clang's sibling `ld.lld`
is preferred over an unrelated PATH LLD. Symlink names are retained for multicall
executables. Explicit or detected-but-broken selections fail rather than silently
substituting another linker. No downloads or system alternatives are changed.

Rust uses the selected Clang driver and its absolute `--ld-path`. The wrapper
opts out of Rust's automatic bundled LLD selection with the GNU-target stable
`-Clinker-features=-lld` and `-Clink-self-contained=-linker` options. This does not
turn off an explicitly selected system LLD. CPU/linker flags are canonicalized
once across nested invocations. Unrelated environment Rust flags are retained;
conflicting raw linker, profile and linker-plugin-LTO flags are rejected. C/C++
dependency compiler variables are not globally overwritten. Cargo-owned ThinLTO
does not require passing Rust bitcode through a potentially different host LLVM
linker plugin.

Before schema generation, the full release launcher links small native and
ThinLTO Rust probes and verifies their ELF architecture/linker identity. Every
published executable is checked again. Tool paths/versions and effective flags
are recorded in `build-manifest.json`; the output directory identity includes a
hash of CPU/profile/linker settings, so changing them does not overwrite another
variant. This is not a claim of bit-for-bit reproducibility across different
machines, native libraries or tool installations.

Example for the supplied LLVM installation and a Skylake deployment baseline:

```sh
make build COMP=cargo VERSION=0.159.0 \
  RELEASE_LINKER=mold RELEASE_CLANG=/usr/lib/llvm-24/bin/clang \
  RELEASE_TARGET_CPU=skylake \
  RELEASE_CACHE_ROOT="/pool/cache/${USER}/codex-release" \
  RELEASE_BUILD_ROOT="/pool/build/${USER}/codex-release"
```

Use `RELEASE_LINKER=lld` for an explicit LLD build, or omit the driver/linker
settings for discovery. The repository's portable CPU default remains `x86-64`;
`RELEASE_TARGET_CPU=native` is explicitly host-specific, not a portable release.

Bazel uses the existing registered hermetic LLVM C/C++ toolchain with the opt-in
`release-linux` config: GNU platform, opt mode, Rust opt-level 3, rules-managed
ThinLTO/one codegen unit and explicit LLD selection. Both build and cquery use
the same config. Host mold/Clang paths are deliberately not injected into Bazel
sandboxes or remote actions; Cargo-only linker arguments are rejected in pure
Bazel mode. Bazel/Rust compilation was not available in this validation environment.

## Inventory failure and release-helper regressions

The reported failure was reproduced with `PYTHONSAFEPATH=1`: `config.py` could not
import its sibling `release_contract` module. It now explicitly adds only its
resolved script directory, not the caller's current directory. Safe-path policy
remains enabled. Generator subprocesses specify UTF-8 decoding and expose failing
commands, exit statuses and diagnostics rather than hiding stderr in a traceback.
Normal compilation validates generators with `--source-only` against the patched
source/schema and does not read `.mcr`; explicit audit comparison remains available.
The V8 artifact resolver is now passed `CODEX_REPO_ROOT` scoped to the disposable
checkout. The shell parser recording target CPU features is also corrected.

`verify_packaging.sh` includes the linker, safe-path and full-workflow regressions.
The workflow test uses fake Rust/Cargo tools, real patch/generator/SQL/ELF/archive
checks, and a small actual Clang/LLD C executable as its disposable payload. It
checks option-specific output identities, pin/flag propagation, failure status
101, publication safety and checkout cleanup. It does NOT compile Rust or Codex,
download V8, or establish the validity of a Bazel build. The tests skip actual
native-link cases when the required installed tools are absent. See
`validation/optimized-build.json` for the checks run for this update.

## Allocative E0119 and compiler selection

`allocative` 0.3.6 inspects the executable named by `RUSTC` in its build script.
Nightly/dev enables `rust_nightly` and a separate `Allocative for !` implementation.
On compilers where `Infallible` aliases `!`, that overlaps its `Infallible` impl.
Selecting a pinned Cargo alone does not bind Cargo's independent compiler overrides.

`scripts/release/rust_toolchain.py` resolves the installed, fully qualified pinned
Rustup toolchain, verifies the compiler release and host plus Cargo/rustdoc versions,
and binds `RUSTC`, `RUSTDOC`, `CARGO_BUILD_RUSTC`, `CARGO_BUILD_RUSTDOC`,
`RUSTUP_TOOLCHAIN` and child-command PATH consistently. It is used by build-codex,
standalone reconciliation/schema generation, reconciled metadata and test commands,
and Rust validation. A selected base with a different pin fails instead of silently
mixing compilers. Enabling unstable features with `RUSTC_BOOTSTRAP` is rejected;
`-1` (which only disables them) is accepted. The native Debian `package-build`
entrypoint still uses its distribution compiler and is not the release wrapper.

The host's opt-in nightly shell setting remains untouched. Cargo/Rustup directories,
sccache configuration and credentials are inherited, not copied or rewritten.
No registry source, dependency version, Cargo.lock, Bazel pin, runtime feature, or
instruction/memory patch is changed for this fix. This is a pinned-release fix,
not a backport making allocative support arbitrary nightly compilers. Existing
Bazel release compilation remains pinned to 1.95.0 through MODULE.bazel; the
separate dated-nightly argument-comment lint toolchain is unchanged.

Run `python3 scripts/release/test_rust_toolchain.py -v` for the 17 orchestration
regressions. They execute the actual launchers with fake tool binaries: they test
selection, environment propagation, argument/status preservation, schema generation,
metadata fallback and cleanup, NOT Rust compilation. `validate-rust.sh` performs
the real allocative and Codex checks when the pinned toolchain is available.

Primary references:
- https://docs.rs/crate/allocative/0.3.6/source/build.rs
- https://github.com/rust-lang/rust/issues/155924
- https://doc.rust-lang.org/cargo/reference/environment-variables.html

## Instruction overrides

Use `config.toml` or the native `<profile_name>.config.toml` under CODEX_HOME.
This source uses separate named profile files, not an invented `[profiles.*]`
loader. Put `instruction_overrides` at the top level in the selected file. Use
absolute paths for operator-authored UTF-8 files; the normal configuration path
resolution remains upstream-owned. The commented example beside this README
uses the supplied host's `/data/codex/usr/home/instructions/` convention. Create
and review each file before enabling its selector. No `.mcr` file is consulted.

`INSTRUCTION_KEYS.md` enumerates all 84 registered steering selectors plus the
qualified tool-description map. The registry covers the selected bundled and
catalog steering surfaces, not conversation histories, tool arguments/results,
UI/status text, learned memory contents, JSON schemas or runtime enforcement.
The word `messages` appears in upstream type/file names; it does not mean those
conversation payloads have become configuration selectors.

Unset selectors preserve current model-catalog/bundled behavior. Empty files
are intentional replacements, except upstream nonempty content-filter and
budget-reminder requirements. File contents are loaded once into an immutable
per-config snapshot. Later file edits require a new config load; no process-global
mutable override cache or background file watcher is introduced.

Precedence is explicit:

* System/base: harness override, existing native model-instructions file,
  `system_instructions_file` (alias `models.base_instructions_file`), then native
  inline instructions. Configuring both aliases is an error.
* Developer: harness override, developer file, then native developer text.
  Operator file text is appended as a separate section; it is not shell code.
* Compact: existing harness/native compact setting or file retains precedence.
  Native root-agent usage-hint text wins over the legacy hierarchical selector.
* Qualified `tools.descriptions."namespace.tool"` wins over convenience aliases.
  It replaces only that complete tool description, including its search/Code Mode
  presentation, not its parameters, implementation, permission checks or results.

Catalog overrides are sparse: unrelated capabilities and future fields remain
intact. Token-budget text does not create or enable a token-budget policy.
Permission/guardian text selection never changes actual OS sandbox, approval,
network, feature or numeric budget controls. Operator-authored guidance can steer
Codex; it is not an enforcement bypass or a promise to remove model-side limits.

Loading uses the selected executor filesystem (including remote executors),
not an assumed local host file read. Limits are 128 files, 256 KiB per file,
4 MiB total and a 30-second aggregate deadline. Nonregular targets, malformed
UTF-8, NULs and invalid qualified tool names are rejected. Symlinks resolving to
regular files are allowed for these selectors; this is NOT a race-free/no-follow
filesystem sandbox. Keep config and instruction directories operator-controlled.
Snapshot Debug shows keys only, but prompts are sent to the model and may appear
in normal upstream diagnostics/rollouts; these files are not a secret store.

Known template values are substituted once, as literal data. New review, goal,
memory and personality adapters accept `{{name}}` or `{{ name }}`; unknown braces
remain literal. Inserted values are not parsed again. Catalog-native templates
retain their current upstream placeholder semantics. For memory templates,
preserve `memory_root`, `memory_extensions_folder_structure`,
`memory_extensions_primary_inputs`, `phase2_workspace_diff_file`, or
`base_path`/`memory_summary` as appropriate. Goal templates accept objective,
tokens_used, token_budget, plus remaining_tokens or time_used_seconds. Objective
escaping, memory summary truncation, rollout redaction and output schemas remain
upstream-owned. The inventory is explicit and must be reviewed on future upstream
updates; the static key-consumer check is not proof that every future string literal
has been classified automatically.

`/prompt` remains distinct: it reads Markdown files from `$CODEX_HOME/.prompt`,
opens a deterministic picker, and inserts selected text into the composer without
submitting it. A leading HTML comment can describe the prompt. Duplicate stems,
symlinks/special files, invalid UTF-8/NULs, oversized files and excessive directory
entries are disabled/rejected. Limits are 128 Markdown files, 4096 entries and
8 MiB total. Unix file opens use O_NOFOLLOW/O_NONBLOCK plus descriptor validation;
this does not claim complete directory-race confinement.

## Memory integrity and upgrades

The existing state/memory architecture, database locations, v1/v2 separation,
rollout inputs, consolidation features and SQLx migration ledger are retained.
All 73 historical SQL files are pinned byte-for-byte in
`scripts/release/migration_baseline.json`. The old blanket memory-patch prohibition
is replaced by immutable-history and per-namespace version checks.

Fork migrations live in `state/memory_hardening_migrations/` after applying the
series. A distinct `_mcr_memory_migrations` ledger stores exact SQL bytes and
versions; it never rewrites `_sqlx_migrations`. Initialization uses BEGIN IMMEDIATE
and commits both the SQL changes and ledger entries together. Errors roll back.
Known migration drift and missing predecessors are errors; already applied newer
fork versions are tolerated when known predecessors are intact. This is the
same forward-compatible intent as the upstream runtime migrator, not a general
schema-downgrade guarantee. Each memory database initializes independently.

Migration 0001 repairs only old REAL-overflow usage counters and adds a partial
running-job lease index. Runtime SQL saturates integer counters, preserves
per-occurrence citation counts, prevents recency/heartbeat timestamps moving
backward, floors retry counts at zero, checks the claimed input watermark on
completion, and prevents a no-output result deleting newer stored output. No
memory text, stage history or selection data is reset. Allocation and usize-to-i64
conversions are bounded at relevant selection/claim points.

Before a deployment, stop writers and make consistent SQLite backups (including
WAL state, preferably through the SQLite backup API), then test against copies.
Never delete or edit a deployed ledger to bypass an error. Add a new immutable
fork migration for later changes. Rollback must be tested with the intended older
binary or restored consistent backups; copying a live main database file alone
is not a reliable rollback plan.

## Protected paths and audit artifacts

All maintained direct edits are under the supplied protected paths: `debian/`,
`scripts/release/`, `patches/release/`, `bazel/`, `Makefile`, `justfile`, `.bazelrc`,
and `.mcr/`.
No additional merge-protection pattern is needed, so the supplied `gitops.env`
is unchanged. Protected helper copies include the whole protected Bazel tree,
not only bazel/release. No host Git aliases, credentials, shell environment script
or Git remote configuration is installed or altered by this package.

`.mcr` is an audit export, never build/runtime truth. Normal compilation and
patch checks do not generate or verify it. An explicit audit refresh can be run
on a reconciled checkout:

```sh
perl scripts/release/instruct.pl --repo-root . --output-root .mcr
python3 scripts/release/config.py --repo-root . --output-file .mcr/config.toml
python3 patches/release/verify_prompt_inventory_contract.py --repo-root .
```

Some audit entries are clearly marked operator-authoring placeholders because
there is no universal static default. Bundled exports are not guaranteed to equal
remote/model-specific catalog text. Do not enable every exported path blindly.

The delivered Git history retains the supplied initial commit plus protected-overlay
maintenance commits. The ZIP represented `vendor/bubblewrap/LICENSE` as a regular
file although the Git index records the `COPYING` symlink; delivery follows the
tracked Git tree. Executable bits are likewise restored from Git.

See `VALIDATION.md` for the checks actually executed and the unverified build gates.

The local `.gitattributes` treats the one-space blank context lines in patch
artifacts as unified-diff syntax. Actual patched source still must pass
`git apply --whitespace=error`; this exception does not apply to Rust or SQL files.
