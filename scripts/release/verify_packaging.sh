#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

LC_ALL=C
TZ=UTC
export LC_ALL TZ

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd -P)"
source "${SCRIPT_DIR}/common.sh"

require_cmd bash
require_cmd dpkg-parsechangelog
require_cmd python3
require_cmd git

cd -- "${REPO_ROOT}"

verify_release_patch_target_hygiene
verify_release_patch_memory_integrity

for script_path in \
  scripts/release/common.sh \
  scripts/release/reconcile.sh \
  scripts/release/check_release_patches.sh \
  scripts/release/build-codex.sh \
  scripts/release/run_in_reconciled_worktree.sh \
  scripts/release/validate-rust.sh \
  scripts/release/refresh_release_patch_3way.sh \
  scripts/release/mcr_sync_protected.sh \
  scripts/release/building.sh \
  scripts/release/install-rustup-toolchain.sh
do
  bash -n "${script_path}"
done

python3 -m py_compile \
  patches/release/verify_prompt_inventory_contract.py \
  patches/release/verify_release_bin_contract.py \
  patches/release/verify_rust_release_source_contract.py \
  scripts/release/codex_version.py \
  scripts/release/release_contract.py \
  scripts/release/release_safety.py \
  scripts/release/test_release_safety.py \
  scripts/release/test_release_tools.py \
  scripts/release/test_release_patches.py \
  scripts/release/rust_toolchain.py \
  scripts/release/test_rust_toolchain.py \
  scripts/release/refresh_app_server_schema.py \
  scripts/release/test_refresh_app_server_schema.py \
  scripts/release/linux_linker.py \
  scripts/release/config.py \
  scripts/release/export_config_instructions.py \
  scripts/release/prepare_completed_output.py \
  scripts/release/test_linux_linker.py \
  scripts/release/test_export_config_instructions.py \
  scripts/release/test_export_pipeline_order.py \
  scripts/release/test_prepare_completed_output.py \
  scripts/release/test_cache_defaults.py \
  scripts/release/test_release_bin_manifest.py \
  scripts/release/test_instruction_inventory.py \
  scripts/release/scan_instruction_surfaces.py \
  scripts/release/test_instruction_surface_scan.py \
  scripts/release/test_build_pipeline.py \
  scripts/release/linux_build_deps.py \
  scripts/release/test_linux_build_deps.py \
  scripts/release/release_workspace.py \
  scripts/release/test_release_workspace.py
python3 scripts/release/test_release_safety.py
python3 scripts/release/test_release_patches.py
python3 scripts/release/test_release_tools.py
python3 scripts/release/test_rust_toolchain.py
python3 scripts/release/test_refresh_app_server_schema.py
python3 scripts/release/test_linux_linker.py
python3 scripts/release/test_export_config_instructions.py
python3 scripts/release/test_export_pipeline_order.py
python3 scripts/release/test_prepare_completed_output.py
python3 scripts/release/test_cache_defaults.py
python3 scripts/release/test_release_bin_manifest.py
python3 scripts/release/test_instruction_inventory.py
# The full inventory scan runs after patch application in check_release_patches
# and build-codex. These fixture tests do not depend on the authoring tree's
# upstream revision and must also run before merge.
python3 -B scripts/release/test_instruction_surface_scan.py \
  InstructionSurfaceScanTests.test_environment_parameter_descriptions_and_transcript_component \
  InstructionSurfaceScanTests.test_protocol_constant_exclusion_does_not_hide_other_prompt_constants \
  InstructionSurfaceScanTests.test_excluded_constant_keeps_manifest_provenance_without_materializing_bytes
python3 scripts/release/test_linux_build_deps.py
python3 scripts/release/test_release_workspace.py
python3 scripts/release/test_build_pipeline.py
python3 scripts/release/codex_version.py validate 0.147.0

dpkg-parsechangelog -SSource >/dev/null
dpkg-parsechangelog -SVersion >/dev/null

git diff --check
