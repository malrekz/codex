# Codex fork refactor: validation report

## Release status

**Source-only validation candidate. No successful Rust/Cargo build or Bazel build
was obtained in this environment. No binary is included.**

The original source and tools were inspected locally. Rustup, rustc, Cargo,
rustfmt and Bazel are not installed, and container network/DNS access could not
supply the missing toolchain. The shipped Rust gate was actually invoked and
exited 1 with `ERROR: missing required command: rustup`. Rust unit/integration
tests, Cargo dependency resolution, native linking, generated-schema equivalence,
rustfmt, clippy, Bazel target analysis and runtime end-to-end scenarios therefore
remain unverified. Static checks and Python SQLite execution do not substitute
for those gates or establish freedom from Rust type/lifetime/API errors.

## Provenance

Base commit: `412c08167463859de2721bbf52e28fd3566315f4`.
Operator-described version: 0.159.0. Actual workspace version: 0.0.0.
Source toolchain pin: 1.95.0. Release target: x86_64-unknown-linux-gnu.
The package does not fetch or silently replace the supplied Codex source.

The delivered working tree keeps upstream source unpatched. All maintained edits
are in supplied GITOPS-protected paths. The Git history retains the original
initial commit plus one protected-overlay-only maintenance commit. The supplied
host `gitops.env`, aliases, Git config and environment shell script are not
modified or installed. No new protection patterns are required.

The original ZIP's executable/symlink inconsistencies are resolved using its
tracked Git tree. Specifically `codex-rs/vendor/bubblewrap/LICENSE` is the tracked
symlink to `COPYING`, not the ZIP's regular-file representation.

## Executed checks

| Check | Result |
|---|---|
| Original active patches against supplied base | Six fail; old 0010 recursion patch applies. |
| New six-patch ordered application | PASS, `git apply --check --index --whitespace=error` then apply. |
| Expected applied-source tree | PASS, exact full Git tree equality with development checkout. |
| Reverse patch round trip | PASS, six reverse index applications return exact clean baseline tree. |
| GNU patch compatibility | PASS, all six with `--batch --forward --fuzz=0`; exact expected tree. |
| Unprotected source preservation | PASS, 8,666 tracked blobs match baseline contents and executable/symlink modes. |
| Direct-edit protection boundary | PASS, all maintained paths match supplied protected patterns. |
| Historical migrations | PASS, all 73 historical SQL file hashes unchanged. |
| Namespace migration versions | PASS, checks applied separately in each state migration namespace. |
| Release binary contract | PASS, 17 executables from 16 current packages. |
| Static instruction/runtime contract | PASS, 84 named keys and inventory bindings; 12 CoreToolRuntime methods preserved. |
| SQLite statement suite | PASS, 12 Python unittest tests (73 historical-file subchecks). |
| Existing release-helper suite | PASS, 7 Python unittest tests. |
| Packaging guard | PASS, including updated copyright patch-path inventory and `git diff --check`. |
| Audit regeneration/consistency | PASS, 84 override exports + 5 static exports + config.toml. |
| Bash/Perl/Python syntax checks | PASS for modified release scripts and verification helpers. |
| Rust gate | BLOCKED: rustup absent; no compile/test pass is claimed. |

The SQLite suite executes the actual SQL files and a Python model of the fork
ledger transaction. It covers overflow/NULL/negative usage, monotonic time,
repeated citation counts, missing rows, owners and input watermarks, stale-output
deletion, heartbeat ownership, rollback, immutable-content drift, missing/future
migration versions, concurrent initialization and independent v1/v2 databases.
It does not execute the async Rust/SQLx adapter; Rust tests for that adapter and
instruction configuration/catalog/TUI behavior are included but unexecuted.

Full command logs and machine-readable checks are in `debian/patches/validation/`.
Temporary paths in these logs identify the validation environment only.

## Implemented boundaries

The new queue uses sparse current model-catalog overrides and immutable per-config
text snapshots. Executor-backed file loading is bounded and rejects invalid text.
The generic tool adapter delegates execution, routing, hooks and policy methods;
only descriptions/search presentation change. Memory storage, rollout redaction,
output schemas, separate v1/v2 stores, runtime limits and upstream SQLx history
are not replaced. New SQL lives in a distinct migration namespace/ledger.

The explicit registry documents 84 named steering leaves and a qualified tool
map. This is not a claim that an automated audit has proved every instruction
literal in the entire repository or future upstream versions is classified.
Conversation payloads and status/history/protocol envelopes are excluded. Empty
or incomplete custom prompts can change model behavior adversely; operators must
review the text and retain necessary runtime placeholders. No prompt option
changes actual sandbox/approval enforcement.

`.mcr` is regenerated only as a human audit export. Runtime and compilation use
source/patches and explicitly selected instruction files, never audit exports.
All future source work should continue in disposable checkouts and be regenerated
as patches, with the complete series revalidated against the chosen upstream base.

## Remaining release gates

Run `scripts/release/validate-rust.sh` on the target build host, then the full
`make build COMP=cargo VERSION=0.159.0` workflow documented in README.md. Bazel
must be analyzed/built separately (`COMP=both` or `COMP=bazel`). Review Rust format
and clippy results in a temporary patched checkout; preserve any fixes as new or
refreshed patches rather than direct edits to the fork's unpatched source.

Run real profile/session and remote-executor override tests, multi-agent/guardian/
review/tool-search/Code Mode/TUI integration scenarios, and SQLite upgrade/rollback
against consistent copies of deployed databases before production use. Generated
schema equivalence requires the actual Rust generator; the included fixture was
updated structurally and has not been certified against that generator here.

See README.md for configuration precedence, resource limits, migration semantics,
build commands, retired keys and protection policy. See INSTRUCTION_KEYS.md for
the complete implemented selector list and default-reference locations.
