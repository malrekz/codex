#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

LC_ALL=C
TZ=UTC
umask 022
export LC_ALL TZ

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"

usage() {
  cat <<'EOF'
Usage: scripts/release/reconcile.sh [options]

Create or reset a detached worktree at the selected base ref, copy the local release
overlay into it, apply the release patch series, regenerate the config schema,
and, only with --sync-generated, refresh the audit-only .mcr artifacts.

Options:
  --base-ref REF        Git ref to checkout before applying release patches.
                        Defaults to the first available ref in:
                        origin/gitlab/mcr/main, gitlab/mcr/main, mcr/main.
  --worktree-dir DIR    Explicit worktree directory to create. Must not be under /tmp.
  --reuse-worktree      Reset/reuse DIR (must be CACHE_ROOT/checkout), adopting the
                        newest eligible legacy checkout when needed. Implies
                        --keep-worktree. All checkout-local edits are disposable.
                        Serializes with release builds using the same cache root.
  --fresh-worktree      Delete and recreate the validated fixed checkout before
                        applying the overlay. Preserves sibling compiler caches.
  --workspace-version VERSION
                        Set codex-rs workspace.package.version after applying
                        the patch series and before generating or compiling.
  --keep-worktree       Preserve the reconciled worktree on exit.
  --skip-generated-artifacts
                        Skip config-schema and generated .mcr refresh.
  --sync-generated      Copy generated .mcr artifacts back into the source repo.
  -h, --help            Show this help text.
EOF
}

require_repo_root() {
  require_release_overlay_root
  [ -f "${REPO_ROOT}/justfile" ] || die "missing ${REPO_ROOT}/justfile"
  [ -f "${REPO_ROOT}/codex-rs/Cargo.toml" ] || die "missing ${REPO_ROOT}/codex-rs/Cargo.toml"
  [ -f "${REPO_ROOT}/scripts/release/instruct.pl" ] || die "missing scripts/release/instruct.pl"
  [ -f "${REPO_ROOT}/scripts/release/config.py" ] || die "missing scripts/release/config.py"
  [ -f "${REPO_ROOT}/scripts/release/codex_version.py" ] || die "missing scripts/release/codex_version.py"
  [ -f "${REPO_ROOT}/scripts/release/instruction_inventory.json" ] || die "missing scripts/release/instruction_inventory.json"
}

copy_overlay_into_worktree() {
  local worktree_dir="$1"
  local path

  require_release_detached_root "${worktree_dir}"
  for path in "${RELEASE_PROTECTED_PATHS[@]}"; do
    [ -n "${worktree_dir}" ] || die "worktree directory must not be empty"
    [ -n "${path}" ] || die "release overlay path must not be empty"
    python3 -B "${REPO_ROOT}/scripts/release/release_safety.py" \
      output "${worktree_dir}/${path}" --allow-detached
    rm -rf -- "${worktree_dir:?}/${path:?}"
    if [ ! -e "${REPO_ROOT}/${path}" ] && [ ! -L "${REPO_ROOT}/${path}" ]; then
      continue
    fi
    mkdir -p -- "$(dirname -- "${worktree_dir}/${path}")"
    cp -R -- "${REPO_ROOT}/${path}" "${worktree_dir}/${path}"
  done
}

apply_release_patches() {
  local worktree_dir="$1"
  local -a patches=()
  local patch
  local series_output

  series_output="$(create_release_scratch_file "reconcile-series")"
  if ! python3 "${worktree_dir}/scripts/release/release_contract.py" \
      print-patch-series \
      --patches-dir "${worktree_dir}/${PATCH_RELEASE_DIR}" \
      --series-file "${worktree_dir}/${PATCH_SERIES_FILE}" >"${series_output}"; then
    rm -f -- "${series_output}"
    return 1
  fi
  mapfile -t patches <"${series_output}"
  rm -f -- "${series_output}"
  [ "${#patches[@]}" -gt 0 ] || die "release patch series is empty"

  (
    cd -- "${worktree_dir}"
    info "Applying ordered Debian patch series from ${PATCH_RELEASE_DIR}"
    for patch in "${patches[@]}"; do
      info "Checking release patch ${patch}"
      run git apply --check --whitespace=error -- "${patch}"
      info "Applying release patch ${patch}"
      run git apply --whitespace=error -- "${patch}"
    done
  )
}

generate_overlay_artifacts() {
  local worktree_dir="$1"
  local schema_jobs="${MCR_SCHEMA_JOBS:-1}"
  local schema_debug="${MCR_SCHEMA_DEV_DEBUG:-0}"

  info "Regenerating config schema inside ${worktree_dir} (CARGO_BUILD_JOBS=${schema_jobs}, CARGO_PROFILE_DEV_DEBUG=${schema_debug})"
  (
    cd -- "${worktree_dir}"
    run env \
      CARGO_BUILD_JOBS="${schema_jobs}" \
      CARGO_INCREMENTAL=0 \
      CARGO_PROFILE_DEV_DEBUG="${schema_debug}" \
      python3 "${worktree_dir}/scripts/release/rust_toolchain.py" \
      --repo-root "${worktree_dir}" -- cargo run \
      --target x86_64-unknown-linux-gnu --manifest-path codex-rs/Cargo.toml \
      -p codex-config-schema --bin codex-write-config-schema
  )

  if [ "${SYNC_GENERATED}" != "true" ]; then
    return 0
  fi

  info "Generating instruction artifacts inside ${worktree_dir}/.mcr"
  run perl "${worktree_dir}/scripts/release/instruct.pl" \
    --repo-root "${worktree_dir}" \
    --output-root "${worktree_dir}/.mcr"

  info "Generating config placeholder inside ${worktree_dir}/.mcr/config.toml"
  run python3 "${worktree_dir}/scripts/release/config.py" \
    --repo-root "${worktree_dir}" \
    --output-file "${worktree_dir}/.mcr/config.toml"
}

sync_generated_artifacts_back() {
  local worktree_dir="$1"
  local source_root="${worktree_dir}/.mcr"
  local dest_root="${REPO_ROOT}/.mcr"

  require_release_authoring_root
  require_release_output_path "${dest_root}/override-instructions"
  require_release_output_path "${dest_root}/static-instructions"
  require_release_output_path "${dest_root}/config.toml"
  [ -d "${source_root}/override-instructions" ] || die "missing ${source_root}/override-instructions"
  [ -d "${source_root}/static-instructions" ] || die "missing ${source_root}/static-instructions"
  [ -f "${source_root}/config.toml" ] || die "missing ${source_root}/config.toml"

  mkdir -p -- "${dest_root}"
  rm -rf -- "${dest_root}/override-instructions" "${dest_root}/static-instructions"
  cp -R -- "${source_root}/override-instructions" "${dest_root}/"
  cp -R -- "${source_root}/static-instructions" "${dest_root}/"
  cp -- "${source_root}/config.toml" "${dest_root}/config.toml"
}

BASE_REF=""
WORKTREE_DIR=""
KEEP_WORKTREE="false"
REUSE_WORKTREE="false"
FRESH_WORKTREE="false"
WORKTREE_CREATED="false"
SKIP_GENERATED_ARTIFACTS="false"
SYNC_GENERATED="false"
WORKSPACE_VERSION=""

while [ $# -gt 0 ]; do
  case "$1" in
    --base-ref)
      [ $# -ge 2 ] || die "--base-ref requires a value"
      BASE_REF="$2"
      shift 2
      ;;
    --worktree-dir)
      [ $# -ge 2 ] || die "--worktree-dir requires a value"
      WORKTREE_DIR="$2"
      shift 2
      ;;
    --workspace-version)
      [ $# -ge 2 ] || die "--workspace-version requires a value"
      WORKSPACE_VERSION="$2"
      shift 2
      ;;
    --reuse-worktree)
      REUSE_WORKTREE="true"
      KEEP_WORKTREE="true"
      shift
      ;;
    --fresh-worktree)
      FRESH_WORKTREE="true"
      shift
      ;;
    --keep-worktree)
      KEEP_WORKTREE="true"
      shift
      ;;
    --skip-generated-artifacts)
      SKIP_GENERATED_ARTIFACTS="true"
      shift
      ;;
    --sync-generated)
      SYNC_GENERATED="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "unknown argument: $1"
      ;;
  esac
done

require_cmd git
require_cmd perl
require_cmd python3
if [ "${SKIP_GENERATED_ARTIFACTS}" != "true" ]; then
  require_cmd rustup
fi
require_repo_root
require_release_authoring_root

verify_release_patch_target_hygiene
verify_release_patch_memory_integrity

if [ -z "${BASE_REF}" ]; then
  BASE_REF="$(resolve_default_base_ref)" || die "failed to resolve a default base ref"
fi
git -C "${REPO_ROOT}" rev-parse --verify --quiet "${BASE_REF}^{commit}" >/dev/null \
  || die "missing git ref: ${BASE_REF}"

if [ "${REUSE_WORKTREE}" = "true" ] && [ -z "${WORKTREE_DIR}" ]; then
  die "--reuse-worktree requires --worktree-dir CACHE_ROOT/checkout"
fi
if [ "${FRESH_WORKTREE}" = "true" ] && [ "${REUSE_WORKTREE}" != "true" ]; then
  die "--fresh-worktree requires --reuse-worktree"
fi
if [ -z "${WORKTREE_DIR}" ]; then
  WORKTREE_DIR="$(create_release_scratch_dir "reconcile")"
fi
case "${WORKTREE_DIR}" in
  /tmp|/tmp/*)
    die "reconciled worktree must use disk-backed release storage, not ${WORKTREE_DIR}"
    ;;
  /*) ;;
  *)
    die "reconciled worktree must be an absolute path: ${WORKTREE_DIR}"
    ;;
esac

cleanup() {
  local rc=$?
  if [ "${WORKTREE_CREATED}" = "true" ] && [ "${KEEP_WORKTREE}" != "true" ]; then
    remove_release_scratch_worktree "${WORKTREE_DIR}"
  elif [ "${WORKTREE_CREATED}" = "true" ]; then
    info "Reconciled worktree retained at ${WORKTREE_DIR}"
  fi
  return "${rc}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

load_release_patch_series
[ "${#RELEASE_PATCHES[@]}" -gt 0 ] || die "no release patches found under ${REPO_ROOT}/${PATCH_RELEASE_DIR}"

if [ "${REUSE_WORKTREE}" = "true" ]; then
  [ "$(basename -- "${WORKTREE_DIR}")" = "checkout" ] \
    || die "--reuse-worktree requires the fixed CACHE_ROOT/checkout path"
  if [ "${FRESH_WORKTREE}" = "true" ]; then
    info "Fresh release checkout requested; the validated fixed checkout will be deleted before recreation"
  fi
  WORKSPACE_CACHE_ROOT="$(dirname -- "${WORKTREE_DIR}")"
  if [ -z "${RELEASE_WORKSPACE_LOCK_FD:-}" ]; then
    acquire_release_workspace_lock "${WORKSPACE_CACHE_ROOT}"
  fi
  # prepare validates the inherited lock, repository identity, detached HEAD,
  # ownership and path boundaries before any reset, clean, or fresh deletion.
  PREPARE_ARGS=(
    prepare
    --repo-root "${REPO_ROOT}"
    --cache-root "${WORKSPACE_CACHE_ROOT}"
    --base-ref "${BASE_REF}"
  )
  if [ "${FRESH_WORKTREE}" = "true" ]; then
    PREPARE_ARGS+=(--fresh)
  fi
  WORKTREE_DIR="$(python3 "${REPO_ROOT}/scripts/release/release_workspace.py" "${PREPARE_ARGS[@]}")"
  WORKSPACE_CACHE_ROOT="$(dirname -- "${WORKTREE_DIR}")"
else
  info "Creating detached worktree at ${WORKTREE_DIR} from ${BASE_REF}"
  run git -C "${REPO_ROOT}" -c color.ui=never -c core.hooksPath=/dev/null worktree add --detach "${WORKTREE_DIR}" "${BASE_REF}"
fi
# Never clean an arbitrary pre-existing directory when worktree creation fails.
WORKTREE_CREATED="true"

info "Copying local release overlay into ${WORKTREE_DIR}"
copy_overlay_into_worktree "${WORKTREE_DIR}"

info "Applying ordered release patch stack"
apply_release_patches "${WORKTREE_DIR}"

if [ -n "${WORKSPACE_VERSION}" ]; then
  info "Setting workspace package version to ${WORKSPACE_VERSION}"
  run python3 "${WORKTREE_DIR}/scripts/release/codex_version.py" \
    set "${WORKSPACE_VERSION}"
fi

if [ "${REUSE_WORKTREE}" = "true" ]; then
  # Cargo checks mtimes even when reset/reapply reproduces identical content.
  # Restore verified unchanged inputs before invoking the schema compiler.
  python3 "${REPO_ROOT}/scripts/release/release_workspace.py" restore \
    --repo-root "${REPO_ROOT}" --cache-root "${WORKSPACE_CACHE_ROOT}"
fi

if [ "${SKIP_GENERATED_ARTIFACTS}" != "true" ]; then
  generate_overlay_artifacts "${WORKTREE_DIR}"

  run_release_verifier_if_present \
    "${WORKTREE_DIR}" \
    "verify_prompt_inventory_contract.py" \
    "Validating instruction inventory after patch application" \
    --source-only

  if [ "${SYNC_GENERATED}" = "true" ]; then
    info "Copying generated .mcr artifacts back into ${REPO_ROOT}"
    sync_generated_artifacts_back "${WORKTREE_DIR}"
  fi
elif [ "${SYNC_GENERATED}" = "true" ]; then
  die "--sync-generated requires generated artifacts; omit --skip-generated-artifacts"
fi

if [ "${REUSE_WORKTREE}" = "true" ]; then
  python3 "${REPO_ROOT}/scripts/release/release_workspace.py" restore \
    --repo-root "${REPO_ROOT}" --cache-root "${WORKSPACE_CACHE_ROOT}" --finish
fi

printf '%s\n' "${WORKTREE_DIR}"
