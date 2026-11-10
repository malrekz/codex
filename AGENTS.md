# Codex release checkout rules

These are instructions for coding agents working on release and patch
maintenance in this repository. They do not impose runtime or production
service policy.

## Compilation test limit

The two-minute limit is a **test-only agent rule**. Fake compiler fixtures,
test compilations, static test subprocesses, and validation harnesses may not
run longer than two minutes; a test that reaches the limit must terminate the
fixture, preserve its diagnostic output, and report the bounded-test failure
without silently retrying it. This rule does not constrain production
`make build`, Cargo, Bazel, schema generation, or release compilation.
Production release commands may run for as long as their real workload
requires.

Static checks, patch application, inventory validation, export generation,
metadata resolution, dependency downloads, and production builds must still use
bounded subprocesses where their own command contract requires it and must
report failures clearly.

## Patch queue

Upstream Rust, TUI, app-server, protocol, configuration, memory, prompt, and
goal source changes belong in the ordered unified patches under
`debian/patches/` and nowhere else in the release workspace. Read the actual
checkout before every mutation. For a pristine checkout, validate every patch
with:

```sh
git apply --check --whitespace=error debian/patches/<patch>
git apply --whitespace=error debian/patches/<patch>
git apply --reverse --check --whitespace=error debian/patches/<patch>
```

Apply the files in `debian/patches/series` order. Keep one operation per target
file in each patch request, reject duplicate target paths, and regenerate a
stale patch from the refreshed checkout instead of guessing hunk positions.
The `.mcr` tree is audit/build output only; runtime code must never read it.

## Release target and binaries

The default release target is always `x86_64-unknown-linux-gnu` (Linux x64).
`make build VERSION=<version>` uses the Cargo release path, the selected Rust
toolchain (nightly by default), the native target CPU, the configured linker,
and exactly two Cargo jobs. `RUSTUP_TOOLCHAIN=<toolchain>` may select another
installed toolchain without changing the target.

The release binary manifest must contain every non-Windows Cargo binary for
Linux x64 across the workspace. Windows sandbox binaries are the only excluded
family. Keep the Cargo binary contract, release packaging lists, and Bazel
release targets synchronized and validate them before any compiler command.

`make build-bazel` uses the same patched disposable checkout and release
inventory for Bazel; it must provide all required local Starlark rules before
invoking Bazel. `make build-both` is an explicit opt-in to run both release
paths. No build target may mutate permissions on `/pool`, `/pool/cache`, or
`/pool/build`.

## Dependency and cache behavior

The disposable patched checkout may recreate its own `codex-rs/Cargo.lock`.
Cargo metadata is refreshed once in normal registry mode: cached registry and
Git inputs are reused, and missing inputs are downloaded as needed. Do not run
an offline attempt followed by an online fallback. The source checkout's lock
file is never modified by release reconciliation.
