#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"
require_release_authoring_root
require_release_external_path "${RUSTUP_HOME:-${HOME:?}/.rustup}"
require_release_external_path "${CARGO_HOME:-${HOME:?}/.cargo}"

rustup toolchain install 1.95.0-x86_64-unknown-linux-gnu \
  --profile minimal \
  --component clippy \
  --component rustfmt \
  --component rust-src
