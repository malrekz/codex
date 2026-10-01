#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

LC_ALL=C
TZ=UTC
export LC_ALL TZ

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"

usage() {
  cat <<'EOF'
Usage: scripts/release/run_in_reconciled_worktree.sh <command> [args...]

Create a temporary reconciled worktree rooted at the current release overlay,
then run the provided command from that worktree root.
EOF
}

if [ "$#" -eq 0 ]; then
  usage >&2
  exit 1
fi

verify_locked_metadata() {
  local manifest_path="$1"
  local lockfile_path
  local before_hash
  local after_hash

  lockfile_path="$(dirname "${manifest_path}")/Cargo.lock"
  [ -f "${lockfile_path}" ] || return 0

  before_hash="$(sha256sum "${lockfile_path}" | awk '{print $1}')"
  if ! "${RUST_RUNNER[@]}" -- cargo metadata \
    --manifest-path "${manifest_path}" --format-version 1 --locked --offline \
    >/dev/null 2>&1; then
    printf 'INFO: offline locked metadata failed; retrying with registry access\n' >&2
    "${RUST_RUNNER[@]}" -- cargo metadata \
      --manifest-path "${manifest_path}" --format-version 1 --locked >/dev/null
  fi
  after_hash="$(sha256sum "${lockfile_path}" | awk '{print $1}')"

  if [ "${before_hash}" != "${after_hash}" ]; then
    die "Cargo.lock changed during locked metadata validation"
  fi
}

WORKTREE_DIR="$(create_release_scratch_dir "reconcile-run")"
cleanup() {
  local rc=$?
  if [ -n "${WORKTREE_DIR:-}" ] && [ -d "${WORKTREE_DIR}" ]; then
    git -C "${REPO_ROOT}" -c color.ui=never worktree remove "${WORKTREE_DIR}" --force >/dev/null 2>&1 || true
    rm -rf -- "${WORKTREE_DIR}" >/dev/null 2>&1 || true
  fi
  return "${rc}"
}
trap cleanup EXIT INT TERM

"${REPO_ROOT}/scripts/release/reconcile.sh" \
  --base-ref HEAD \
  --keep-worktree \
  --skip-generated-artifacts \
  --worktree-dir "${WORKTREE_DIR}" >/dev/null

cd -- "${WORKTREE_DIR}"
RUST_RUNNER=(python3 "${WORKTREE_DIR}/scripts/release/rust_toolchain.py" --repo-root "${WORKTREE_DIR}")
# Report a toolchain error once, before the offline/online metadata fallback.
"${RUST_RUNNER[@]}" --check
if [ -f codex-rs/Cargo.toml ]; then
  verify_locked_metadata "${WORKTREE_DIR}/codex-rs/Cargo.toml"
fi
"${RUST_RUNNER[@]}" -- "$@"
