#!/usr/bin/env bash
# Run from the unpatched fork: all Rust commands execute in a disposable checkout.
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"
require_cmd rustup
require_cmd python3
# Match Makefile release selection; a validation override remains explicit.
export RELEASE_RUST_TOOLCHAIN="${RELEASE_RUST_TOOLCHAIN:-${RELEASE_TOOLCHAIN:-${RUSTUP_TOOLCHAIN:-nightly}}}"
export CARGO_BUILD_JOBS="${RELEASE_CARGO_JOBS:-${RELEASE_JOBS:-${CARGO_BUILD_JOBS:-2}}}"
[[ "${CARGO_BUILD_JOBS}" =~ ^[1-9][0-9]*$ ]] || die "Cargo jobs must be a positive integer"
if [ "$#" -eq 0 ]; then
  exec "${SCRIPT_DIR}/run_in_reconciled_worktree.sh" \
    bash scripts/release/validate-rust.sh --reconciled
fi
[ "$#" -eq 1 ] && [ "$1" = --reconciled ] || die "usage: scripts/release/validate-rust.sh"
require_release_detached_root "${REPO_ROOT}"
[ -f "${REPO_ROOT}/codex-rs/state/src/memory_hardening.rs" ] || die "patch series has not been applied"
export CARGO_BUILD_TARGET=x86_64-unknown-linux-gnu
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$(release_scratch_root)/rust-validation-target}"
require_release_external_path "${CARGO_TARGET_DIR}"
export RUST_MIN_STACK=8388608
export CARGO_INCREMENTAL=0
export CARGO_PROFILE_RELEASE_INCREMENTAL=false
export CARGO_PROFILE_RELEASE_OPT_LEVEL="${RELEASE_CARGO_OPT_LEVEL:-3}"
export CARGO_PROFILE_RELEASE_LTO="${RELEASE_CARGO_LTO:-thin}"
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS="${RELEASE_CARGO_CODEGEN_UNITS:-1}"
export CARGO_PROFILE_RELEASE_DEBUG="${RELEASE_CARGO_DEBUG:-none}"
export RELEASE_TARGET_CPU="${RELEASE_TARGET_CPU:-native}"
cd -- "${REPO_ROOT}"
python3 patches/release/verify_release_bin_contract.py --repo-root . --backend cargo
python3 patches/release/verify_rust_release_source_contract.py --repo-root .
python3 scripts/release/test_memory_sql.py
python3 scripts/release/verify_runtime_no_mcr.py --repo-root .
python3 scripts/release/verify_memory_no_git_baseline.py --repo-root .
cd codex-rs
cargo_cmd=(python3 "${SCRIPT_DIR}/rust_toolchain.py" --repo-root "${REPO_ROOT}" -- cargo)
python3 "${SCRIPT_DIR}/rust_toolchain.py" --repo-root "${REPO_ROOT}" --check --check-linker
# Refresh embedded public protocol bundles before checking or testing consumers.
python3 "${SCRIPT_DIR}/refresh_app_server_schema.py" \
  --repo-root "${REPO_ROOT}" --target "${CARGO_BUILD_TARGET}" --jobs "${CARGO_BUILD_JOBS}"
# Isolate the reported transitive dependency failure before the full checks.
"${cargo_cmd[@]}" check --target "${CARGO_BUILD_TARGET}" --lib -p allocative
"${cargo_cmd[@]}" check --target "${CARGO_BUILD_TARGET}" \
  -p codex-cli -p codex-state -p codex-models-manager -p codex-prompts -p codex-config \
  -p codex-memories-write -p codex-mcp-extension \
  -p codex-code-mode-runtime -p codex-plugin-host -p codex-tcp-tunnel \
  -p codex-thread-manager-sample -p codex-app-server -p codex-queue-extension \
  -p codex-guardian-v2 -p codex-agent-message-board-host -p codex-tui \
  -p codex-exec -p codex-exec-server-cli
# Like the release build, use the trusted generator inside the disposable
# checkout. Do this before schema fixture tests so they exercise the schema
# actually shipped by the patched runtime, not the pre-generation upstream
# fixture. The second generation below still checks exact derivation equality.
"${cargo_cmd[@]}" run --target "${CARGO_BUILD_TARGET}" \
  -p codex-config-schema --bin codex-write-config-schema -- --out "${REPO_ROOT}/codex-rs/core/config.schema.json"
# Include integration tests as well as library tests for changed subsystems.
"${cargo_cmd[@]}" test --target "${CARGO_BUILD_TARGET}" \
  -p codex-config -p codex-prompts -p codex-models-manager -p codex-state \
  -p codex-memories-extension -p codex-memories-write -p codex-goal-extension -p codex-core \
  -p codex-mcp-extension -p codex-tui \
  -p codex-code-mode-runtime -p codex-plugin-host -p codex-tcp-tunnel
# Verify both generated schema modes and the actual host filesystem/RPC path.
"${cargo_cmd[@]}" test --target "${CARGO_BUILD_TARGET}" \
  -p codex-app-server-protocol --lib
"${cargo_cmd[@]}" test --target "${CARGO_BUILD_TARGET}" \
  -p codex-exec-server --lib exclusive_file_tests
"${cargo_cmd[@]}" test --target "${CARGO_BUILD_TARGET}" \
  -p codex-app-server --test all fs_create_file_is_exclusive_and_rejects_oversized_payloads
"${cargo_cmd[@]}" test --target "${CARGO_BUILD_TARGET}" \
  -p codex-app-server --test all fs_persistent_storage_operations_are_bounded_and_file_only
"${cargo_cmd[@]}" test --target "${CARGO_BUILD_TARGET}" \
  -p codex-app-server --test all fs_list_bounded_directory_enforces_count_without_following_links
"${cargo_cmd[@]}" test --target "${CARGO_BUILD_TARGET}" \
  -p codex-exec-server --lib local_file_system_read::tests
mkdir -p -- "${CARGO_TARGET_DIR}"
schema="$(mktemp "${CARGO_TARGET_DIR}/config-schema.XXXXXX.json")"
trap 'rm -f -- "${schema}"' EXIT
"${cargo_cmd[@]}" run --target "${CARGO_BUILD_TARGET}" \
  -p codex-config-schema --bin codex-write-config-schema -- --out "${schema}"
python3 - core/config.schema.json "${schema}" <<'PY'
import json, sys
with open(sys.argv[1], encoding='utf-8') as a, open(sys.argv[2], encoding='utf-8') as b:
    if json.load(a) != json.load(b):
        raise SystemExit('config schema differs from Rust derivation; refresh the schema patch in a temporary checkout')
PY
"${cargo_cmd[@]}" build --release --target "${CARGO_BUILD_TARGET}" -p codex-cli --bin codex
"${CARGO_TARGET_DIR}/${CARGO_BUILD_TARGET}/release/codex" --version
