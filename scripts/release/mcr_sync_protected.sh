#!/usr/bin/env bash
set -euo pipefail

LC_ALL=C
TZ=UTC
export LC_ALL TZ
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"
require_release_authoring_root
cd -- "${REPO_ROOT}"

usage() {
  cat <<'EOF'
Usage: scripts/release/mcr_sync_protected.sh [--apply] [--no-push] [mirror-ref ...]

Preview a mirror-to-authored-branch sync while preserving protected paths and
their absence. --apply performs the merge and creates its commit locally.
The current checkout must already be on the authored branch. This helper never
checks out another branch, fetches, pushes, tags, or promotes release branches.
--no-push is accepted for compatibility; this helper always leaves delivery to
the caller. Default input ref: origin/gitlab/mcr/main.
EOF
}

apply=false
mirror_refs=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --apply) apply=true; shift ;;
    --no-push) shift ;;
    --help|-h) usage; exit 0 ;;
    --*) die "unsupported option: $1" ;;
    *) mirror_refs+=("$1"); shift ;;
  esac
done
if [ "${#mirror_refs[@]}" -eq 0 ]; then
  mirror_refs=("origin/gitlab/mcr/main")
fi
for ref in "${mirror_refs[@]}"; do
  case "${ref}" in
    origin/gitlab/mcr/main|origin/gitlab/mcr/staging|gitlab/mcr/main|gitlab/mcr/staging) ;;
    *) die "unsupported read-only mirror input: ${ref}" ;;
  esac
  git rev-parse --verify --quiet "${ref}^{commit}" >/dev/null || die "missing input ref: ${ref}"
done

if [ "${apply}" != true ]; then
  for ref in "${mirror_refs[@]}"; do
    printf 'Preview of upstream changes from %s (protected paths will be preserved):\n' "${ref}"
    git --no-pager diff --stat HEAD..."${ref}" -- .
  done
  printf '%s\n' 'Preview only. Use --apply to sync into the current authored branch.'
  exit 0
fi

[ "${EUID}" -ne 0 ] || die "refusing to sync as root"
require_cmd flock
acquire_release_workspace_lock "${RELEASE_CACHE_ROOT:-/pool/cache/mcramer/codex}"
require_release_authoring_root
[ -z "$(git status --porcelain --untracked-files=normal)" ] \
  || die "sync requires a clean worktree; commit or preserve current changes first"
if git rev-parse --verify --quiet MERGE_HEAD >/dev/null; then
  die "an existing merge is in progress"
fi
merge_started=false
cleanup() {
  local rc=$?
  if [ "${merge_started}" = true ]; then
    # Never abort an operation in a worktree whose branch changed externally.
    if python3 -B "${SCRIPT_DIR}/release_safety.py" source "${REPO_ROOT}"; then
      git -c core.hooksPath=/dev/null merge --abort || true
    fi
  fi
  return "${rc}"
}
trap cleanup EXIT

for ref in "${mirror_refs[@]}"; do
  require_release_authoring_root
  if git merge-base --is-ancestor "${ref}" HEAD; then
    printf 'Current authored branch already contains %s\n' "${ref}"
    continue
  fi
  before="$(git rev-parse HEAD)"
  merge_started=true
  if ! git -c core.hooksPath=/dev/null -c merge.autoStash=false \
      merge --no-ff --no-commit --no-overwrite-ignore "${ref}"; then
    git rev-parse --verify --quiet MERGE_HEAD >/dev/null \
      || die "merge did not start; source and mirror refs were left unchanged"
  fi
  require_release_authoring_root
  for path in "${RELEASE_PROTECTED_PATHS[@]}"; do
    require_release_output_path "${REPO_ROOT}/${path}"
    if [ -n "$(git ls-tree --name-only "${before}" -- "${path}")" ]; then
      git restore --source="${before}" --staged --worktree -- "${path}"
    else
      # Remove only files imported by the merge; never recursively delete
      # unrelated untracked files when a protected path was absent.
      git rm -r --force --ignore-unmatch -- "${path}" >/dev/null
    fi
  done
  [ -z "$(git diff --name-only --diff-filter=U)" ] \
    || die "upstream merge has conflicts outside protected paths; aborting this sync"
  require_release_authoring_root
  git -c core.hooksPath=/dev/null -c commit.gpgsign=false commit \
    -m "merge: sync ${ref} into the authored branch preserving protected paths"
  merge_started=false
done
printf '%s\n' 'Local authored-branch sync complete. Mirror refs were used only as inputs.'
