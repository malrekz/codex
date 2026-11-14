#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"
require_release_authoring_root
cd -- "${REPO_ROOT}"

# Fast native Cargo release build; Make supplies nightly, native x86-64 CPU
# tuning, mold/LLD selection, two-job parallelism, and all release binaries.
make build VERSION=0.167.0

# Optional explicit toolchain selection:
# make build VERSION=0.167.0 RUSTUP_TOOLCHAIN=nightly
