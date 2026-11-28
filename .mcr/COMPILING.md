# Compiling Codex release binaries

This file is the operator reference for the Linux release build entry points in
this checkout. The supported release target is always `x86_64-unknown-linux-gnu`
on a Linux x86-64 host. The release wrapper rejects another target or host
architecture before it reaches Cargo or Bazel.

Run release entrypoints from the authored checkout. They refuse a read-only
mirror checkout before creating output or launching tools. Generated output is
published only to that authored checkout's protected `.mcr/COMPLETED/` directory.
An output/cache override cannot select a mirror worktree; symlink destinations
are refused. Source compilation and schema generation use the detached build
worktree, and caches and final binary archives stay outside Git worktrees.

The normal command is:

```sh
make build VERSION=0.167.0
```

That command uses the Cargo backend, deletes and recreates the fixed detached
release checkout, applies the release overlay, validates the patched source
contracts, exports the completed instruction files, generates the config schema,
and builds every binary listed in
`scripts/release/release-bins.txt`, verifies the ELF outputs, and publishes the
archive under `/pool/build/codex/latest/`.

The production `/pool/cache/mcramer` and `/pool/build` parent roots are
pre-provisioned. The release workflow does not `chmod` or `chown` those roots;
it creates or updates only the owned `/pool/cache/mcramer/codex` and
`/pool/build/codex` child entries, such as the checkout lock, `checkout/`,
compiler caches, staging directories, and release artifacts. Each Makefile
release target deletes the validated detached Git worktree at
`/pool/cache/mcramer/codex/checkout`, recreates it from the selected base ref,
copies the allowed release overlay, and applies the ordered patch series.
Sibling Cargo and Bazel caches remain intact. The source
manifest that must exist before starting is the one in the cloned repository
(`codex-rs/Cargo.toml`); the cache checkout manifest is created by this
reconciliation step. The cache and build roots must be absolute, owned,
writable, disk-backed paths; paths under `/tmp` are rejected.

To select the Rust version explicitly, use the Make variable named by the Rust
tooling convention:

```sh
make build VERSION=0.167.0 RUSTUP_TOOLCHAIN=nightly
```

`RUSTUP_TOOLCHAIN` is translated to the release wrapper's `--toolchain` option.
The default is the installed `nightly` channel. You may provide an exact stable
version such as `1.95.0`, an exact stable target-qualified name, `nightly`, or a
dated nightly such as `nightly-2026-11-01`. Floating stable/beta channels are
rejected, and rustup auto-install remains disabled. `VERSION` changes the
workspace package version in the disposable release checkout before schema
generation and compilation; Cargo itself has no `--version` build flag.

The default build is optimized for a complete, fast release:

| Setting | Default |
| --- | --- |
| backend | Cargo (`COMP=cargo`) |
| target | `x86_64-unknown-linux-gnu` |
| target CPU | `native` (host CPU features; override with `RELEASE_TARGET_CPU=x86-64` for portability) |
| linker | `auto`: Clang with mold, then Clang with LLD, then the system linker |
| parallel jobs | `2` |
| Cargo jobs | `2` |
| Cargo profile | `--release` |
| LTO | `thin` |
| optimization level | `3` |
| debug information | `none` |
| codegen units | `1` |
| incremental compilation | disabled for release builds |
| dependency mode | Cargo may refresh `Cargo.lock` in the disposable checkout |

The wrapper removes only the disposable checkout's `codex-rs/Cargo.lock` and
refreshes metadata once without `--locked`. Cargo uses the persistent cache for
packages already present and downloads only missing registry or Git inputs. The
source checkout's lockfile is never changed by release reconciliation.

The release patch series includes `0007`, `0008`, and `0009`. Patch `0007` pins the Buck2 `allocative` and
`allocative_derive` packages to a nightly-compatible upstream revision. The
registry `allocative` 0.3.6 source declares overlapping implementations for
`Infallible` and `!` when nightly enables its compatibility configuration;
modern Rust treats `Infallible` as the never-type alias. The selected Buck2
revision is `84921dd4e8412c984e8acbf159fcfceddb25325c`; it removes the
trait-level `rustc_trivial_field_reads` attribute rejected by current nightly
Rust while retaining the allocative `bumpalo` 3.20.3 floor, matching the
workspace's `bumpalo` 3.20.3 requirement. The same revision carries
Starlark's `hashbrown` 0.17 pins so its `HashTable` types match allocative's
implementations. The disposable lock is regenerated from that complete patched
graph. This pin is applied in the
disposable patched checkout and keeps the default nightly toolchain usable
without modifying the unpatched source checkout. Patch `0008` pins
`rama-error` to `0.3.0-alpha.4` so Cargo cannot combine Rama alpha.4 crates
with the incompatible stable 0.3.0 error API.
Patch `0009` refreshes the instruction-override catalog constructors with
upstream default fields so new approval and permission message fields remain
preserved.

The default linker selection does not assume a fixed LLVM version. It searches
the absolute `PATH` for Clang, mold, and `ld.lld`; `auto` prefers mold and falls
back to LLD when mold is unavailable. To require one backend explicitly:

```sh
make build VERSION=0.167.0 RELEASE_LINKER=mold
make build VERSION=0.167.0 RELEASE_LINKER=lld
```

Use `RELEASE_CLANG=/absolute/path/to/clang` and
`RELEASE_LINKER_PATH=/absolute/path/to/mold-or-ld.lld` only when the automatic
tool discovery is not appropriate. The release linker helper injects the
selected absolute driver and linker through Cargo's encoded Rust flags and
rejects conflicting raw linker/profile flags.

## Make targets

`build` is the canonical release target and defaults to Cargo. These aliases
select a backend while retaining the same reconciliation, validation, schema,
staging, and publication recipe:

```sh
make build-cargo VERSION=0.167.0
make build-bazel VERSION=0.167.0
make build-both VERSION=0.167.0
```

`build-cargo` is equivalent to `make build COMP=cargo`; `build-bazel` is
equivalent to `make build COMP=bazel`; and `build-both` runs Bazel validation and
Cargo publication for comparison. The normal `build` target does not run Bazel.
The release manifest contains every discovered non-Windows Cargo binary,
including test and helper binaries; the Bazel release filegroup is checked
against the same set. Only the two Windows sandbox packages are excluded.

Limit concurrency for a memory-constrained host, or request exactly two Cargo
jobs, with:

```sh
make build VERSION=0.167.0 RELEASE_JOBS=2 RELEASE_CARGO_JOBS=2
```

`RELEASE_JOBS` controls the selected backend's generic job limit. If
`RELEASE_CARGO_JOBS` is omitted, Cargo inherits `RELEASE_JOBS`. The release
wrapper separately validates both values as positive integers.

The package convenience target is intentionally narrower than the release
target. It builds only the `codex` binary from the active checkout and does not
apply the release patch workflow or publish the complete binary archive:

```sh
make package-build

cargo build \
  --manifest-path codex-rs/Cargo.toml \
  --target x86_64-unknown-linux-gnu \
  --release \
  -p codex-cli \
  --bin codex
```

## Complete Make defaults and overrides

The release-related Make variables and their defaults are:

```text
RELEASE_BUILD_SCRIPT=$(REPO_ROOT)/scripts/release/build-codex.sh
RELEASE_BUILD_ROOT=/pool/build/codex
RELEASE_CACHE_ROOT=/pool/cache/mcramer/codex
RELEASE_TARGET=x86_64-unknown-linux-gnu
RELEASE_TARGET_CPU=native
RELEASE_LINKER=auto
RELEASE_CLANG=
RELEASE_LINKER_PATH=
RELEASE_TOOLCHAIN=$(RUSTUP_TOOLCHAIN or nightly)
RELEASE_BAZEL_TARGET=//bazel/release:release-binaries
RELEASE_JOBS=2
RELEASE_CARGO_JOBS=2
RELEASE_CARGO_LTO=thin
RELEASE_CARGO_OPT_LEVEL=3
RELEASE_CARGO_DEBUG=none
RELEASE_CARGO_CODEGEN_UNITS=1
RELEASE_RUSTC_THREADS=1
RELEASE_BASE_REF=mcr/main
RELEASE_ARCHIVE_NAME=codex.tar.gz
VERSION=(empty unless supplied by the caller)
COMP=cargo
```

The `RELEASE_RUSTC_THREADS` option remains for compatibility with existing
automation. Rust does not expose a separate release thread flag; actual
compiler concurrency is controlled by `RELEASE_CARGO_JOBS`.

The release script also accepts these direct options. Values shown in brackets
are the defaults used when the option is omitted:

```text
--comp MODE                         [cargo]  cargo, bazel, or both
--base-ref REF                      [first available mcr/main mirror]
--build-root DIR                    [/pool/build/codex]
--cache-root DIR                    [/pool/cache/mcramer/codex]
--target TRIPLE                     [x86_64-unknown-linux-gnu]
--toolchain CHANNEL                 [nightly; exact stable or dated nightly]
--target-cpu CPU                    [native]
--linker MODE                       [auto]   auto, mold, lld, or system
--clang PATH                        [automatic absolute PATH discovery]
--linker-path PATH                 [automatic; requires --linker mold/lld]
--version VERSION                   [workspace version unchanged]
--bazel-target LABEL                [//bazel/release:release-binaries]
--rustc-threads N                   [1; compatibility option]
--jobs N                            [2]
--cargo-jobs N                      [--jobs value]
--cargo-lto MODE                    [thin]   off, false, thin, fat, or true
--cargo-opt-level N                 [3]      0, 1, 2, 3, s, or z
--cargo-debug MODE                  [none]
--cargo-codegen-units N             [1]
```

The direct equivalent of the default Make invocation is:

```sh
JOBS=2
scripts/release/build-codex.sh \
  --comp cargo \
  --build-root /pool/build/codex \
  --cache-root /pool/cache/mcramer/codex \
  --target x86_64-unknown-linux-gnu \
  --target-cpu native \
  --linker auto \
  --toolchain nightly \
  --jobs "${JOBS}" \
  --cargo-jobs "${JOBS}" \
  --cargo-lto thin \
  --cargo-opt-level 3 \
  --cargo-debug none \
  --cargo-codegen-units 1 \
  --rustc-threads 1 \
  --base-ref mcr/main \
  --version 0.167.0
```

## Cargo command assembled by the wrapper

After the release checkout has been reconciled, Cargo has refreshed its lockfile
and dependencies have been fetched, the Cargo backend runs
this inner command. It is documentation of the command after bootstrap; do not
run it as the first command in a fresh clone. The wrapper resolves the selected
Cargo, rustc, and rustdoc through
rustup and supplies the selected absolute Clang/ELF linker through
`CARGO_ENCODED_RUSTFLAGS`.

```sh
JOBS=2
CHECKOUT_DIR="${RELEASE_CACHE_ROOT:-/pool/cache/mcramer/codex}/checkout"
cargo build \
  --manifest-path "${CHECKOUT_DIR}/codex-rs/Cargo.toml" \
  --workspace \
  --exclude codex-windows-sandbox \
  --exclude codex-windows-sandbox-service \
  --release \
  --target x86_64-unknown-linux-gnu \
  --jobs "${JOBS}" \
  --bin apply_patch \
  --bin bwrap \
  --bin codex \
  --bin codex-app-server \
  --bin codex-app-server-test-client \
  --bin codex-app-server-test-notify-capture \
  --bin codex-code-mode-host \
  --bin codex-exec \
  --bin codex-exec-server \
  --bin codex-execpolicy \
  --bin codex-file-search \
  --bin codex-linux-sandbox \
  --bin codex-message-board-mcp \
  --bin codex-network-proxy \
  --bin codex-plugin-test-helper \
  --bin codex-responses-api-proxy \
  --bin codex-stdio-to-uds \
  --bin codex-thread-manager-sample \
  --bin codex-tui \
  --bin codex-voice-host \
  --bin codex-write-config-schema \
  --bin custom_ca_probe \
  --bin exec-server \
  --bin logs_client \
  --bin md-events \
  --bin rmcp_test_server \
  --bin test_mcp_2026_discovery_stdio_server \
  --bin test_mcp_2026_stdio_server \
  --bin test_notify_capture \
  --bin test_stdio_server \
  --bin test_streamable_http_server \
  --bin write_hooks_schema_fixtures
```

The wrapper sets these release environment values before invoking Cargo:

```text
RUSTUP_TOOLCHAIN=nightly-x86_64-unknown-linux-gnu
CARGO_HOME=/pool/cache/mcramer/codex/cargo-home
CARGO_TARGET_DIR=/pool/cache/mcramer/codex/target
CARGO_BUILD_TARGET=x86_64-unknown-linux-gnu
CARGO_NET_GIT_FETCH_WITH_CLI=true
CARGO_INCREMENTAL=0
CARGO_PROFILE_RELEASE_INCREMENTAL=false
CARGO_PROFILE_RELEASE_LTO=thin
CARGO_PROFILE_RELEASE_OPT_LEVEL=3
CARGO_PROFILE_RELEASE_DEBUG=none
CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1
```

The linker helper adds these release-owned Rust codegen settings, with the
absolute paths selected on the host:

```text
-Ctarget-cpu=native
-Clinker=/absolute/path/to/clang
-Clinker-flavor=gcc
-Clinker-features=-lld
-Clink-self-contained=-linker
-Clink-arg=--ld-path=/absolute/path/to/mold-or-ld.lld
```

The schema generator is run before the final Cargo build with the selected
release toolchain:

```sh
cargo run \
  --target x86_64-unknown-linux-gnu \
  --manifest-path codex-rs/Cargo.toml \
  -p codex-config-schema \
  --bin codex-write-config-schema \
  -- \
  --out codex-rs/core/config.schema.json
```

## Bazel command assembled by the wrapper

`make build-bazel VERSION=0.167.0` selects the hermetic LLVM toolchain from
`.bazelrc` and runs the release target below. The target owns the complete
release binary set; the wrapper resolves its outputs and then runs the same
publication checks. The protected Bazel overlay supplies the checked-in
`bazel/rules/runtime_package.bzl` archive rule and the hermetic
`bazel/tools/dsymutil` shim before patch application. `ensure_bazel` downloads
only the pinned Bazel executable into the selected cache root when `bazel` or
`both` is requested; Cargo mode does not install or invoke Bazel.

```sh
JOBS=2
bazel \
  --output_user_root=/pool/cache/mcramer/codex/bazel/output-user-root \
  build \
  --disk_cache=/pool/cache/mcramer/codex/bazel/disk-cache \
  --repository_cache=/pool/cache/mcramer/codex/bazel/repository-cache \
  --repo_contents_cache=/pool/cache/mcramer/codex/bazel/repository-contents-cache \
  --compilation_mode=opt \
  --config=release-linux \
  --jobs "${JOBS}" \
  --@rules_rust//rust/settings:extra_rustc_flag=-Ctarget-cpu=native \
  //bazel/release:release-binaries
```

The matching output query is:

```sh
JOBS=2
bazel \
  --output_user_root=/pool/cache/mcramer/codex/bazel/output-user-root \
  cquery \
  --disk_cache=/pool/cache/mcramer/codex/bazel/disk-cache \
  --repository_cache=/pool/cache/mcramer/codex/bazel/repository-cache \
  --repo_contents_cache=/pool/cache/mcramer/codex/bazel/repository-contents-cache \
  --compilation_mode=opt \
  --config=release-linux \
  --@rules_rust//rust/settings:extra_rustc_flag=-Ctarget-cpu=native \
  --output=files \
  //bazel/release:release-binaries
```

`.bazelrc` supplies optimized release settings for this config: thin LTO, one
codegen unit, `-Copt-level=3`, and hermetic LLVM LLD. Host mold/Clang paths are
Cargo-only; they are never injected into Bazel actions.

## Release ordering and artifacts

The wrapper performs these steps in order:

1. Validate the release overlay and patch-series contracts.
2. Validate, delete, and recreate `/pool/cache/mcramer/codex/checkout` from the
   selected base ref; sibling compiler and Bazel caches remain untouched.
3. Apply the ordered Debian patch series with strict `git apply --check` and
   zero-fuzz application.
4. Force-remove and recreate the invoking source repository's
   `.mcr/COMPLETED/` directory so no prior export survives.
5. Validate instruction inventory, source contracts, memory SQL, and runtime
   `.mcr` boundaries against the patched checkout.
6. Export the exact post-patch instruction bytes into the invoking repository at
   `.mcr/COMPLETED/config-instructions/`. The source bytes still come from the
   reconciled checkout under `/pool/cache/mcramer/codex/checkout`.
7. Apply the requested workspace `VERSION`.
8. Generate and validate the config schema, then copy the generated schema to
   `.mcr/COMPLETED/config.schema.json` in the invoking authored repository. Generate
   `.mcr/COMPLETED/config.toml` from that schema and the patched instruction
   inventory so all supported settings and instruction bindings are included.
9. Refresh the disposable checkout's lockfile, fetch dependencies, and build every release binary with the selected
   backend.
10. Verify ELF/linker identity, stage binaries, and publish the archive.

The raw Cargo manifest path shown above is therefore an output of step 2, not a
required directory in the cloned source tree. If `/pool/cache/mcramer/codex/checkout` is
removed, the next `make build VERSION=...` recreates it automatically.

The latest successful release is published at:

```text
/pool/build/codex/latest/bin/
/pool/build/codex/latest/codex.tar.gz
/pool/build/codex/latest/build-manifest.json
/pool/build/codex/latest/config.schema.json
```

The main `codex` executable is also copied to
`codex-rs/target/dist/build/codex` by the Makefile after the release wrapper
returns successfully.

The release wrapper never compiles the active source tree. Its reusable checkout
and compiler caches are outside the repository, and the source workspace remains
unchanged by the reconciliation step.
