# Compilation and build authorization

Compilations and builds are prohibited unless the user explicitly instructs you
to perform them for the current task. A request to fix, inspect, validate, or test
code does not authorize compilation or a build.

This restriction includes direct compiler or linker invocations and indirect
compilation through Cargo, rustc, Make, Bazel, packaging scripts, tests, build
wrappers, dependency installation, linker probes, or schema generators. Commands
such as `cargo check`, `cargo test`, `cargo clippy`, and `cargo run` also require
explicit authorization because they can compile code.

Before running a check, inspect its entrypoint and relevant prerequisites to
confirm that it cannot compile or build. Use static inspection, syntax parsing,
patch applicability checks, and verified non-compiling checks when compilation
has not been explicitly authorized. Do not start a build in the background or
delegate compilation to another agent to bypass this rule.
