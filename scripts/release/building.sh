# Fast native Cargo release build; Make supplies nightly, native x86-64 CPU
# tuning, mold/LLD selection, two-job parallelism, and all release binaries.
make build VERSION=0.167.0

# Optional explicit toolchain selection:
# make build VERSION=0.167.0 RUSTUP_TOOLCHAIN=nightly
