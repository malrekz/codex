SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c

REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
DIST_DIR ?= codex-rs/target/dist
BUILD_ARTIFACT_DIR ?= $(DIST_DIR)/build
STAGE_ARTIFACT_DIR ?= $(DIST_DIR)/stage
DEBIAN_SOURCE_ARTIFACT_DIR ?= $(DIST_DIR)/source
DEBIAN_PACKAGE_ARTIFACT_DIR ?= $(DIST_DIR)/debian
GITLAB_ARTIFACT_DIR ?= $(DIST_DIR)/gitlab

EMPTY :=
SPACE := $(EMPTY) $(EMPTY)
TAB := $(shell printf '\t')

RUST_MANIFEST_PATH ?= codex-rs/Cargo.toml
RUST_PACKAGE ?= codex-cli
RUST_BINARY ?= codex
RUST_PROFILE ?= release
RUST_TARGET ?= x86_64-unknown-linux-gnu
RUST_TARGET_DIR ?= $(if $(strip $(CARGO_TARGET_DIR)),$(CARGO_TARGET_DIR),codex-rs/target)
PACKAGE_CARGO_FLAGS ?= --manifest-path $(RUST_MANIFEST_PATH) --target $(RUST_TARGET) --release -p $(RUST_PACKAGE) --bin $(RUST_BINARY)
PACKAGE_BINARY_PATH ?= $(RUST_TARGET_DIR)/$(RUST_TARGET)/$(RUST_PROFILE)/$(RUST_BINARY)

RELEASE_BUILD_SCRIPT ?= $(REPO_ROOT)/scripts/release/build-codex.sh
RELEASE_BUILD_ROOT ?= /pool/build/codex
RELEASE_CACHE_ROOT ?= /pool/cache/mcramer/codex
RELEASE_TARGET ?= $(RUST_TARGET)
RELEASE_TARGET_CPU ?= native
RELEASE_LINKER ?= auto
RELEASE_CLANG ?=
RELEASE_LINKER_PATH ?=
RELEASE_TOOLCHAIN ?= $(if $(strip $(RUSTUP_TOOLCHAIN)),$(RUSTUP_TOOLCHAIN),nightly)
RELEASE_BAZEL_TARGET ?= //bazel/release:release-binaries
# Keep release memory use bounded and deterministic across hosts.
RELEASE_JOBS ?= 2
RELEASE_CARGO_JOBS ?= $(RELEASE_JOBS)
# Preserve the performance-oriented upstream release profile explicitly while
# bounding compiler concurrency separately with RELEASE_CARGO_JOBS and
# RELEASE_RUSTC_THREADS.
RELEASE_CARGO_LTO ?= thin
RELEASE_CARGO_OPT_LEVEL ?= 3
RELEASE_CARGO_DEBUG ?= none
RELEASE_CARGO_CODEGEN_UNITS ?= 1
RELEASE_RUSTC_THREADS ?= 1
RELEASE_BASE_REF ?= mcr/main
VERSION ?=
COMP ?= cargo
RELEASE_ARCHIVE_NAME ?= codex.tar.gz
RELEASE_LATEST_DIR := $(RELEASE_BUILD_ROOT)/latest
RELEASE_ARCHIVE_PATH := $(RELEASE_LATEST_DIR)/$(RELEASE_ARCHIVE_NAME)
RELEASE_ARCHIVE_CHECKSUM_PATH := $(RELEASE_ARCHIVE_PATH).sha256
RELEASE_CONFIG_SCHEMA_PATH := $(RELEASE_LATEST_DIR)/config.schema.json
BUILD_ARTIFACT_PATH ?= $(BUILD_ARTIFACT_DIR)/$(RUST_BINARY)

RELEASE_BUILD_ARGS := --comp "$(COMP)" \
	--build-root "$(RELEASE_BUILD_ROOT)" \
	--cache-root "$(RELEASE_CACHE_ROOT)" \
	--target "$(RELEASE_TARGET)" \
	--target-cpu "$(RELEASE_TARGET_CPU)"
ifneq ($(filter both cargo,$(strip $(COMP))),)
RELEASE_BUILD_ARGS += --linker "$(RELEASE_LINKER)"
ifneq ($(strip $(RELEASE_CLANG)),)
RELEASE_BUILD_ARGS += --clang "$(RELEASE_CLANG)"
endif
ifneq ($(strip $(RELEASE_LINKER_PATH)),)
RELEASE_BUILD_ARGS += --linker-path "$(RELEASE_LINKER_PATH)"
endif
ifneq ($(strip $(RELEASE_TOOLCHAIN)),)
RELEASE_BUILD_ARGS += --toolchain "$(RELEASE_TOOLCHAIN)"
endif
endif
ifneq ($(filter both bazel,$(strip $(COMP))),)
ifneq ($(strip $(RELEASE_BAZEL_TARGET)),)
RELEASE_BUILD_ARGS += --bazel-target "$(RELEASE_BAZEL_TARGET)"
endif
endif
ifneq ($(strip $(RELEASE_JOBS)),)
RELEASE_BUILD_ARGS += --jobs "$(RELEASE_JOBS)"
endif
ifneq ($(filter both cargo,$(strip $(COMP))),)
ifneq ($(strip $(RELEASE_CARGO_JOBS)),)
RELEASE_BUILD_ARGS += --cargo-jobs "$(RELEASE_CARGO_JOBS)"
endif
ifneq ($(strip $(RELEASE_CARGO_LTO)),)
RELEASE_BUILD_ARGS += --cargo-lto "$(RELEASE_CARGO_LTO)"
endif
ifneq ($(strip $(RELEASE_CARGO_OPT_LEVEL)),)
RELEASE_BUILD_ARGS += --cargo-opt-level "$(RELEASE_CARGO_OPT_LEVEL)"
endif
ifneq ($(strip $(RELEASE_CARGO_DEBUG)),)
RELEASE_BUILD_ARGS += --cargo-debug "$(RELEASE_CARGO_DEBUG)"
endif
ifneq ($(strip $(RELEASE_CARGO_CODEGEN_UNITS)),)
RELEASE_BUILD_ARGS += --cargo-codegen-units "$(RELEASE_CARGO_CODEGEN_UNITS)"
endif
ifneq ($(strip $(RELEASE_RUSTC_THREADS)),)
RELEASE_BUILD_ARGS += --rustc-threads "$(RELEASE_RUSTC_THREADS)"
endif
endif
ifneq ($(strip $(RELEASE_BASE_REF)),)
RELEASE_BUILD_ARGS += --base-ref "$(RELEASE_BASE_REF)"
endif
ifneq ($(strip $(VERSION)),)
RELEASE_BUILD_ARGS += --version "$(VERSION)"
endif

DEBIAN_SOURCE_FLAGS ?= -S -sa -us -uc
DEBIAN_SBUILD_FLAGS ?= --no-run-lintian
DEBIAN_SOURCE_FLAGS_ARG ?= $(subst $(SPACE),$(TAB),$(strip $(DEBIAN_SOURCE_FLAGS)))
DEBIAN_SBUILD_FLAGS_ARG ?= $(subst $(SPACE),$(TAB),$(strip $(DEBIAN_SBUILD_FLAGS)))
APTLY_CHANNEL ?= stable
TEST_BOOTSTRAP_COMMAND ?= command -v cargo-nextest >/dev/null 2>&1 || cargo install --locked cargo-nextest
RECONCILED_WORKTREE_RUNNER ?= ./scripts/release/run_in_reconciled_worktree.sh
# CI may check out only HEAD; callers can explicitly select a mirror revision.
# Use the same selection for make verify and make test unless the caller
# explicitly requests a different patch-only verification base.
RELEASE_TEST_BASE_REF ?= HEAD
RELEASE_PATCH_TEST_BASE_REF ?= $(RELEASE_TEST_BASE_REF)

PACKAGE_VERSION := $(shell dpkg-parsechangelog -SVersion 2>/dev/null || printf '0.0.0')
STAGE_BUNDLE_BASENAME ?= $(RUST_BINARY)-$(PACKAGE_VERSION)-$(RUST_TARGET)
STAGE_BUNDLE_PATH ?= $(STAGE_ARTIFACT_DIR)/$(STAGE_BUNDLE_BASENAME).tar.gz
STAGE_CHECKSUM_PATH ?= $(STAGE_BUNDLE_PATH).sha256

.PHONY: verify test build build-cargo build-bazel build-both stage publish \
	package-build package-install package-clean publish-gitlab-bundle

verify:
	RELEASE_PATCH_TEST_BASE_REF="$(RELEASE_PATCH_TEST_BASE_REF)" \
		./scripts/release/verify_packaging.sh

test:
	RELEASE_CACHE_ROOT="$(RELEASE_CACHE_ROOT)" \
		RELEASE_BASE_REF="$(RELEASE_TEST_BASE_REF)" \
		RELEASE_RUST_TOOLCHAIN="$(RELEASE_TOOLCHAIN)" \
		CARGO_BUILD_JOBS="$(RELEASE_CARGO_JOBS)" \
		CI_TEST_BOOTSTRAP_COMMAND="$${CI_TEST_BOOTSTRAP_COMMAND:-$(TEST_BOOTSTRAP_COMMAND)}" \
		"$(RECONCILED_WORKTREE_RUNNER)" \
		bash -c 'python3 scripts/release/refresh_app_server_schema.py --repo-root "$PWD" --target "$1" --jobs "$2" && cd codex-rs && bash -c "$CI_TEST_BOOTSTRAP_COMMAND" && just test -p $(RUST_PACKAGE)' \
		bash "$(RELEASE_TARGET)" "$(RELEASE_CARGO_JOBS)"

build:
	"$(RELEASE_BUILD_SCRIPT)" $(RELEASE_BUILD_ARGS)
	test -x "$(RELEASE_LATEST_DIR)/bin/$(RUST_BINARY)"
	test -f "$(RELEASE_ARCHIVE_PATH)"
	test -f "$(RELEASE_ARCHIVE_CHECKSUM_PATH)"
	test -f "$(RELEASE_CONFIG_SCHEMA_PATH)"
	install -d -m 0755 "$(BUILD_ARTIFACT_DIR)"
	install -m 0755 "$(RELEASE_LATEST_DIR)/bin/$(RUST_BINARY)" "$(BUILD_ARTIFACT_PATH)"

# Explicit backend entry points. Recursive Make expands RELEASE_BUILD_ARGS only
# after the requested backend is set, while retaining the shared release recipe.
build-cargo:
	$(MAKE) build COMP=cargo

build-bazel:
	$(MAKE) build COMP=bazel

build-both:
	$(MAKE) build COMP=both

stage:
	test -f "$(RELEASE_ARCHIVE_PATH)" || { \
		printf "missing release archive: %s\nRun the build stage first and restore its artifacts before staging.\n" "$(RELEASE_ARCHIVE_PATH)" >&2; \
		exit 1; \
	}
	install -d -m 0755 "$(STAGE_ARTIFACT_DIR)"
	rm -f -- "$(STAGE_BUNDLE_PATH)" "$(STAGE_CHECKSUM_PATH)"
	install -m 0644 "$(RELEASE_ARCHIVE_PATH)" "$(STAGE_BUNDLE_PATH)"
	sha256sum -- "$(STAGE_BUNDLE_PATH)" > "$(STAGE_CHECKSUM_PATH)"

publish:
	printf "Generic publish flows now live in the shared GitLab delivery pipeline.\n" >&2
	exit 1

publish-gitlab-bundle:
	@$(MAKE) publish

package-build:
	cargo build $(PACKAGE_CARGO_FLAGS)

package-install: package-build
	install -D -m 0755 "$(PACKAGE_BINARY_PATH)" "$(DESTDIR)/usr/bin/$(RUST_BINARY)"

package-clean:
	rm -rf -- "$(BUILD_ARTIFACT_DIR)" "$(STAGE_ARTIFACT_DIR)" "$(GITLAB_ARTIFACT_DIR)" "$(DEBIAN_SOURCE_ARTIFACT_DIR)" "$(DEBIAN_PACKAGE_ARTIFACT_DIR)"
