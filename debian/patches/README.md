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
| `0005` | Bounded `.prompt` discovery, draft-only prompt insertion, `/prompt` compatibility, `/init` instruction resolution, and current TUI composer coverage. |
| `0006` | Current Bazel module and compiler-compatibility edits that remain absent from the supplied source tree. |
| `0007` | Pins the Buck2 `allocative` and `allocative_derive` packages to the nightly-compatible upstream revision until a registry release contains the never-type alias fix. |

The protected Bazel overlay restores the release Starlark archive rule and
hermetic `dsymutil` shim before a Bazel reconciliation. `release-bins.txt` and
`bazel/release/BUILD.bazel` are checked as one contract containing every
discovered non-Windows Cargo binary; only the two Windows sandbox packages are
excluded.

Patch `0007` is applied only to the disposable patched checkout. The registry
`allocative` 0.3.6 source emits both `Allocative for Infallible` and
`Allocative for !` on nightly, while current Rust treats `Infallible` as the
never type alias. The pinned Buck2 revision contains the compatible source, so
the release workflow can retain its nightly default without editing the
unpatched source checkout.

Do not apply individual patches in isolation. A disposable archive of the
upstream commit must pass strict zero-fuzz checks for every entry:

```sh
git apply --check --whitespace=error debian/patches/<patch>
git apply --whitespace=error debian/patches/<patch>
git apply --reverse --check --whitespace=error debian/patches/<patch>
```

The release build scripts validate, delete, and recreate the fixed release
checkout for each Makefile build, then apply this series, validate the inventory,
export completed instruction content, run source contracts and memory SQL checks,
and only then proceed to schema or compiler steps. Before export, the invoking source repository's
`.mcr/completed/` directory is force-recreated so stale output cannot survive.
The completed export is written to:

```
${REPO_ROOT}/.mcr/completed/config-instructions/
${REPO_ROOT}/.mcr/completed/config.schema.json
```

The instruction bytes are read from the patched `${CHECKOUT_DIR}`; only the
completed output is published into the unpatched repository that ran `make`.
Cargo metadata is refreshed without `--locked` after the optional version
override, first with `--offline` and then with registry access if the local
cache cannot resolve the manifest. `Cargo.lock` may change inside the
disposable checkout. The active source checkout is never modified by that
refresh, and the next Makefile build starts from a newly recreated release
checkout.

The validation run for this maintenance task intentionally did not invoke
`make build`: Rust compilation, Cargo build/test, `rustc`, `rustup` compilation,
Bazel compilation, and Rust binary execution were deliberately skipped. The
`make build` workflow itself remains the full release workflow and reaches schema
generation and compilation only after the completed export and source contracts.
Its ordering is tested with a fake pipeline, and the exporter and inventory are
validated with Python tests. A target release host must perform its own approved
Rust/Bazel build after reviewing the patches.

## Instruction resolution and export

The machine-readable registry is
[`scripts/release/instruction_inventory.json`](../../scripts/release/instruction_inventory.json).
It has 85 configurable override assets, two native configuration bindings, two
dynamic bindings (qualified tool descriptions and inline selector strings), 60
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
through `FsReadDirectory`, `FsGetMetadata`, and `FsReadFile` before read/delete.
The bare `/goal` composer offers exactly `New goal`, `Select goal`, `Delete goal`,
`Resume recent goal`, `Edit recent goal`, `Save recent goal`, and `Clear recent
goal`. Existing `/goal <instructions>`, `/goal resume`, `/goal clear`, pause,
and edit transitions remain available.

See [`VALIDATION.md`](VALIDATION.md) for the checks actually run and the checks
intentionally omitted, and [`INSTRUCTION_KEYS.md`](INSTRUCTION_KEYS.md) for the
exported registry view.
