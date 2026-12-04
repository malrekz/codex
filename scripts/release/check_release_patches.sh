#!/usr/bin/env bash
set -euo pipefail

LC_ALL=C
TZ=UTC
export LC_ALL TZ

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"

require_release_overlay_root
cd "${REPO_ROOT}"

[ "$#" -le 1 ] || die "usage: scripts/release/check_release_patches.sh [base-ref]"
requested_base_ref="${1:-HEAD}"
base_ref="$(git rev-parse --verify --quiet --end-of-options "${requested_base_ref}^{commit}")" \
  || die "missing patch-check base ref: ${requested_base_ref}"

verify_release_patch_target_hygiene
verify_release_patch_memory_integrity

echo "Validating release patches against ${requested_base_ref} (${base_ref})."

patches=()
enforce_independent_apply="${RELEASE_PATCH_ENFORCE_INDEPENDENT_APPLY:-0}"
load_release_patch_series
patches=("${RELEASE_PATCHES[@]}")

[ "${#patches[@]}" -gt 0 ] || die "release patch series is empty"

# Source-only validation does not need a Cargo target directory.
tmp_worktree=""
independent_worktree=""
cleanup() {
  local rc=$?
  if [ -n "${tmp_worktree}" ] && [ -d "${tmp_worktree}" ]; then
    remove_release_scratch_worktree "${tmp_worktree}"
  fi
  if [ -n "${independent_worktree}" ] && [ -d "${independent_worktree}" ]; then
    remove_release_scratch_worktree "${independent_worktree}"
  fi
  return "${rc}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
tmp_worktree="$(create_release_scratch_dir "patch-check")"

if [ "${enforce_independent_apply}" = "1" ]; then
  echo "Verifying independent patch applicability in a clean worktree (${base_ref})..."
  independent_worktree="$(create_release_scratch_dir "patch-independent")"
  git -c color.ui=never -c core.hooksPath=/dev/null worktree add --detach "${independent_worktree}" "${base_ref}" >/dev/null
  for patch in "${patches[@]}"; do
    echo "Checking independent release patch ${patch}"
    git -C "${independent_worktree}" -c color.ui=never apply --check "${APPLY_EXCLUDES[@]}" "${patch}"
  done
else
  echo "Skipping independent patch applicability checks; ordered application is the enforced contract."
fi

echo "Reconciling ordered patch application in a clean worktree (${base_ref})..."
"${REPO_ROOT}/scripts/release/reconcile.sh" \
    --base-ref "${base_ref}" \
    --worktree-dir "${tmp_worktree}" \
    --skip-generated-artifacts \
    --keep-worktree >/dev/null


echo "Verifying instruction inventory and model-facing surfaces after ordered patch application..."
python3 -B "${tmp_worktree}/${RELEASE_VERIFY_DIR}/verify_prompt_inventory_contract.py" \
  --repo-root "${tmp_worktree}" --source-only
python3 -B "${tmp_worktree}/scripts/release/scan_instruction_surfaces.py" \
  --repo-root "${tmp_worktree}"

echo "Verifying migration numeric versions are unique after ordered patch application..."
python3 "${tmp_worktree}/${RELEASE_VERIFY_DIR}/verify_unique_migration_versions.py" \
  --migrations-dir "${tmp_worktree}/codex-rs/state/migrations"

echo "Verifying Debian GNU release bin contract after ordered patch application..."
python3 "${tmp_worktree}/${RELEASE_VERIFY_DIR}/verify_release_bin_contract.py" \
  --repo-root "${tmp_worktree}"

echo "Verifying Rust release source contracts after ordered patch application..."
python3 "${tmp_worktree}/${RELEASE_VERIFY_DIR}/verify_rust_release_source_contract.py" \
  --repo-root "${tmp_worktree}"

python3 -B "${tmp_worktree}/scripts/release/test_memory_sql.py"
python3 -B "${tmp_worktree}/scripts/release/verify_runtime_no_mcr.py" --repo-root "${tmp_worktree}"
python3 -B "${tmp_worktree}/scripts/release/verify_memory_no_git_baseline.py" --repo-root "${tmp_worktree}"

echo "Patch/source checks do not compile Rust; run validate-rust.sh separately."


if [ "${enforce_independent_apply}" = "1" ]; then
  echo "Release patches apply cleanly both independently and in order (${#patches[@]} patch(es)) on ${base_ref}."
else
  echo "Release patches apply cleanly in order (${#patches[@]} patch(es)) on ${base_ref}."
fi
