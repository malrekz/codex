make build COMP=cargo VERSION=0.159.0 \
  RELEASE_LINKER=mold \
  RELEASE_CLANG=/usr/lib/llvm-24/bin/clang \
  RELEASE_TARGET_CPU=skylake \
  RELEASE_BASE_REF=mcr/main \
  RELEASE_CACHE_ROOT="/pool/cache/${USER}/codex-release" \
  RELEASE_BUILD_ROOT="/pool/build/${USER}/codex-release"
