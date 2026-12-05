#!/usr/bin/env python3
"""Selection tests use fake tools; the separately marked native test links C."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_linker as linker

ROOT = Path(__file__).resolve().parents[2]


class LinuxLinkerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="codex linker tools ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = {"PATH": str(self.bin), "RELEASE_TARGET_CPU": "skylake"}
        self.tool("clang", "clang version 24.0.0")
        self.tool("mold", "mold 2.42.1 (compatible with GNU ld)")
        self.tool("ld.lld", "LLD 24.0.0 (compatible with GNU linkers)")
        self.tool("cc", "cc (Debian) 14.0.0")

    def tool(self, name: str, version: str, *, directory: Path | None = None) -> Path:
        path = (directory or self.bin) / name
        path.write_text(f"#!{sys.executable} -S\nimport sys\n"
                        f"assert sys.argv[1:] == ['--version']\nprint({version!r})\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_auto_prefers_mold_with_clang_and_absolute_paths(self) -> None:
        env = linker.configure_environment(self.env)
        selection = json.loads(env["RELEASE_LINKER_CONFIG"])
        self.assertEqual(selection["backend"], "mold")
        self.assertEqual(selection["driver"], str(self.bin / "clang"))
        self.assertEqual(selection["linker"], str(self.bin / "mold"))
        self.assertIn(f"-Clink-arg=--ld-path={self.bin / 'mold'}", linker.inherited_flags(env))
        self.assertIn("-Clinker-features=-lld", linker.inherited_flags(env))
        self.assertIn("-Clink-self-contained=-linker", linker.inherited_flags(env))
        self.assertEqual(env[linker.TARGET_KEY + "_LINKER"], str(self.bin / "clang"))

    def test_auto_falls_back_to_lld_only_when_mold_is_absent(self) -> None:
        (self.bin / "mold").unlink()
        env = linker.configure_environment(self.env)
        self.assertEqual(env["RELEASE_LINKER"], "lld")
        self.assertIn("--ld-path=" + str(self.bin / "ld.lld"), env["CARGO_ENCODED_RUSTFLAGS"])

    def test_explicit_lld_overrides_installed_mold(self) -> None:
        env = linker.configure_environment(self.env | {"RELEASE_LINKER": "lld"})
        self.assertEqual(env["RELEASE_LINKER"], "lld")
        self.assertNotIn("mold", env["CARGO_ENCODED_RUSTFLAGS"])

    def test_explicit_system_is_an_opt_out(self) -> None:
        env = linker.configure_environment(self.env | {"RELEASE_LINKER": "system"})
        self.assertEqual(env["RELEASE_LINKER"], "system")
        self.assertNotIn("--ld-path", env["CARGO_ENCODED_RUSTFLAGS"])
        self.assertIsNone(json.loads(env["RELEASE_LINKER_CONFIG"])["linker"])

    def test_missing_requested_linker_is_not_silently_replaced(self) -> None:
        (self.bin / "mold").unlink()
        with self.assertRaisesRegex(linker.LinkerError, "no silent fallback"):
            linker.configure_environment(self.env | {"RELEASE_LINKER": "mold"})

    def test_missing_clang_uses_system_driver_only_in_auto_or_system(self) -> None:
        (self.bin / "clang").unlink()
        env = linker.configure_environment(self.env)
        self.assertEqual(env["RELEASE_LINKER"], "system")
        self.assertEqual(env[linker.TARGET_KEY + "_LINKER"], str(self.bin / "cc"))
        for backend in ("mold", "lld"):
            with self.assertRaisesRegex(linker.LinkerError, "requires an installed Clang"):
                linker.configure_environment(self.env | {"RELEASE_LINKER": backend})

    def test_debian_versioned_tools_are_found(self) -> None:
        for name in ("clang", "ld.lld", "mold"):
            (self.bin / name).unlink()
        self.tool("clang-23", "clang version 23.0.0")
        self.tool("clang-24", "clang version 24.0.0")
        self.tool("ld.lld-24", "LLD 24.0.0")
        selection = linker.select_linker(self.env)
        self.assertEqual(selection["driver"], str(self.bin / "clang-24"))
        self.assertEqual(selection["linker"], str(self.bin / "ld.lld-24"))

    def test_lld_multicall_symlink_is_not_dereferenced(self) -> None:
        (self.bin / "ld.lld").unlink()
        self.tool("lld", "LLD 24.0.0")
        (self.bin / "ld.lld").symlink_to("lld")
        selection = linker.select_linker(self.env | {"RELEASE_LINKER": "lld"})
        self.assertEqual(selection["linker"], str(self.bin / "ld.lld"))

    def test_clang_directory_lld_precedes_an_unrelated_path_lld(self) -> None:
        llvm = self.root / "llvm/bin"
        llvm.mkdir(parents=True)
        self.tool("clang", "clang version 24.0.0", directory=llvm)
        self.tool("ld.lld", "LLD 24.0.0", directory=llvm)
        selected = linker.select_linker(self.env | {"RELEASE_LINKER": "lld", "RELEASE_CLANG": str(llvm / "clang")})
        self.assertEqual(selected["linker"], str(llvm / "ld.lld"))

    def test_exact_linker_override_works_with_spaces(self) -> None:
        path = self.tool("custom mold", "mold 2.42.1")
        env = linker.configure_environment(self.env | {"RELEASE_LINKER": "mold", "RELEASE_LINKER_PATH": str(path)})
        self.assertIn(f"-Clink-arg=--ld-path={path}", linker.inherited_flags(env))

    def test_invalid_options_and_paths_fail(self) -> None:
        for changes in (
            {"RELEASE_LINKER": "gold"}, {"RELEASE_CLANG": "clang"},
            {"RELEASE_LINKER_PATH": str(self.bin / "mold")},
            {"RELEASE_CLANG": str(self.root / "missing")},
            {"RELEASE_LINKER": "mold", "RELEASE_LINKER_PATH": "mold"},
            {"RELEASE_TARGET_CPU": "native -Copt-level=0"},
        ):
            with self.subTest(changes=changes), self.assertRaises(linker.LinkerError):
                linker.configure_environment(self.env | changes)

    def test_wrong_or_empty_version_fails_instead_of_falling_back(self) -> None:
        for version in ("GNU ld 2.42", ""):
            self.tool("mold", version)
            with self.assertRaises(linker.LinkerError):
                linker.select_linker(self.env)

    def test_nonexecutable_explicit_path_fails(self) -> None:
        (self.bin / "mold").chmod(0o644)
        with self.assertRaises(linker.LinkerError):
            linker.select_linker(self.env | {"RELEASE_LINKER": "mold", "RELEASE_LINKER_PATH": str(self.bin / "mold")})

    def test_unsafe_path_components_are_not_searched(self) -> None:
        self.assertEqual(linker.safe_search_path({"PATH": f"relative::{self.bin}:./bin"}), str(self.bin))
        self.assertIsNone(linker.find_tool("clang", {"PATH": ":relative:."}))
        self.assertIsNone(linker.find_tool("clang", {"PATH": ""}))

    def test_rustflag_environment_precedence_including_empty_values(self) -> None:
        choices = {
            "RUSTFLAGS": "-C force-frame-pointers=yes",
            linker.TARGET_KEY + "_RUSTFLAGS": "--cfg=target_choice",
            "CARGO_BUILD_RUSTFLAGS": "--cfg=build_choice",
        }
        self.assertEqual(linker.inherited_flags(choices), ["-C", "force-frame-pointers=yes"])
        self.assertEqual(linker.inherited_flags(choices | {"CARGO_ENCODED_RUSTFLAGS": ""}), [])
        self.assertEqual(linker.inherited_flags({linker.TARGET_KEY + "_RUSTFLAGS": "--cfg=target_choice"}), ["--cfg=target_choice"])
        self.assertEqual(linker.inherited_flags({"CARGO_BUILD_RUSTFLAGS": "--cfg=build_choice"}), ["--cfg=build_choice"])

    def test_owned_selectors_are_replaced_once_other_flags_and_env_preserved(self) -> None:
        flags = "--cfg=keep\x1f-C\x1ftarget-cpu=native\x1f-Clinker=/old/gcc\x1f--codegen=linker-flavor=ld\x1f-Cforce-frame-pointers=yes"
        inherited = self.env | {"CARGO_ENCODED_RUSTFLAGS": flags, "SSH_AUTH_SOCK": "/private/socket", "CC": "gcc"}
        before = dict(inherited)
        result = linker.configure_environment(inherited)
        values = linker.inherited_flags(result)
        self.assertEqual(sum(value.startswith("-Ctarget-cpu=") for value in values), 1)
        self.assertIn("-Ctarget-cpu=skylake", values)
        self.assertIn("--cfg=keep", values)
        self.assertIn("-Cforce-frame-pointers=yes", values)
        self.assertEqual(result["CC"], "gcc")
        self.assertEqual(result["SSH_AUTH_SOCK"], inherited["SSH_AUTH_SOCK"])
        self.assertEqual(inherited, before)
        self.assertEqual(linker.configure_environment(result), result)

    def test_conflicting_linker_and_profile_flags_are_rejected(self) -> None:
        for value in ("-Clink-arg=-fuse-ld=lld", "-C link-args=-B/another/toolchain", "-Clto=fat",
                      "-Clinker-plugin-lto", "-Copt-level=0", "-Cembed-bitcode=no", "-C"):
            with self.subTest(value=value), self.assertRaises(linker.LinkerError):
                linker.configure_environment(self.env | {"RUSTFLAGS": value})

    def test_cargo_output_naming_flags_cannot_be_overridden(self) -> None:
        for flags in (
            ["-o", "/tmp/output"],
            ["-o/tmp/output"],
            ["--out-dir", "/tmp/output"],
            ["--out-dir=/tmp/output"],
            ["-C", "extra-filename=-custom"],
            ["-Cextra-filename=-custom"],
            ["--codegen=extra-filename=-custom"],
            ["--codegen", "extra-filename=-custom"],
        ):
            for key, value in (
                ("RUSTFLAGS", " ".join(flags)),
                ("CARGO_ENCODED_RUSTFLAGS", linker.SEPARATOR.join(flags)),
            ):
                with self.subTest(flags=flags, key=key), self.assertRaisesRegex(
                    linker.LinkerError, "Cargo-managed artifacts"
                ):
                    linker.configure_environment(self.env | {key: value})
        # The scanner must not mistake a native linker argument for a rustc
        # output path override.
        env = linker.configure_environment(self.env | {"RUSTFLAGS": "-Clink-arg=-Wl,--as-needed"})
        self.assertIn("-Clink-arg=-Wl,--as-needed", linker.inherited_flags(env))

    def test_lto_is_not_injected_globally_into_schema_or_host_tools(self) -> None:
        env = linker.configure_environment(self.env)
        flags = linker.inherited_flags(env)
        self.assertFalse(any(flag.startswith(("-Clto", "-Clinker-plugin-lto")) for flag in flags))

    def test_elf_architecture_and_file_type_are_checked(self) -> None:
        path = self.root / "elf-header"
        valid = bytearray(20)
        valid[:7] = b"\x7fELF\x02\x01\x01"
        valid[16:18] = b"\x03\x00"
        valid[18:20] = b"\x3e\x00"
        path.write_bytes(valid)
        linker.verify_elf(path, "system", self.env)
        for offset, replacement in ((0, b"not-"), (4, b"\x01"), (5, b"\x02"),
                                    (6, b"\x00"), (16, b"\x01\x00"), (18, b"\x28\x00")):
            invalid = bytearray(valid)
            invalid[offset:offset + len(replacement)] = replacement
            path.write_bytes(invalid)
            with self.subTest(offset=offset), self.assertRaises(linker.LinkerError):
                linker.verify_elf(path, "system", self.env)

    def test_cli_execution_retains_encoding_and_safe_path_policy(self) -> None:
        env = self.env | {"PYTHONSAFEPATH": "1", "PYTHONWARNDEFAULTENCODING": "1"}
        result = subprocess.run([sys.executable, "-S", "-W", "error::EncodingWarning", str(ROOT / "scripts/release/linux_linker.py")],
                                env=env, encoding="utf-8", capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["backend"], "mold")

    def test_actual_shell_cpu_feature_parser_keeps_features(self) -> None:
        source = (ROOT / "scripts/release/build-codex.sh").read_text(encoding="utf-8")
        function = source[source.index("detect_rust_target_features() {"):source.index("ensure_rust_toolchain() {")]
        command = ("run_with_release_rust() { printf '%s\\n' 'target_feature=\"sse2\"' "
                   "'target_feature=\"avx2\"' 'target_arch=\"x86_64\"'; };\n" + function +
                   "\ndetect_rust_target_features 1.95.0 x86_64-unknown-linux-gnu skylake\n")
        result = subprocess.run(["bash", "-e", "-c", command], encoding="utf-8", capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "avx2,sse2")

    def test_make_passes_linker_settings_only_to_cargo_modes(self) -> None:
        for backend in ("cargo", "both", "bazel"):
            result = subprocess.run(["make", "-n", "build", f"COMP={backend}", "RELEASE_LINKER=lld",
                                     "RELEASE_CLANG=/usr/lib/llvm-24/bin/clang", "RELEASE_LINKER_PATH=/usr/lib/llvm-24/bin/ld.lld"],
                                    cwd=ROOT, encoding="utf-8", capture_output=True, check=True)
            self.assertEqual('--linker "lld"' in result.stdout, backend != "bazel")
            self.assertEqual('--clang "/usr/lib/llvm-24/bin/clang"' in result.stdout, backend != "bazel")
            self.assertEqual('--linker-path "/usr/lib/llvm-24/bin/ld.lld"' in result.stdout, backend != "bazel")

    def test_bazel_build_and_cquery_share_hermetic_release_config(self) -> None:
        source = (ROOT / "scripts/release/build-codex.sh").read_text(encoding="utf-8")
        for name, end in (("build_bazel_release_target", "query_bazel_release_outputs"),
                          ("query_bazel_release_outputs", "bazel_info_value")):
            body = source[source.index(name + "() {"):source.index(end + "() {")]
            self.assertIn("--config=release-linux", body)
            self.assertNotIn("RELEASE_CLANG", body)
            self.assertNotIn("RELEASE_LINKER_PATH", body)
        config = (ROOT / ".bazelrc").read_text(encoding="utf-8")
        for setting in ("lto=thin", "codegen_units=1", "-Copt-level=3", "--linkopt=-fuse-ld=lld"):
            self.assertIn(setting, config)


class NativeLinkerTest(unittest.TestCase):
    def test_actual_clang_lld_native_link_and_elf_identity(self) -> None:
        env = {"PATH": os.environ.get("PATH", os.defpath), "RELEASE_LINKER": "lld"}
        if not linker.find_tool("clang", env, versioned=True) or not linker.find_tool("ld.lld", env, versioned=True):
            self.skipTest("installed Clang and LLD are required for the actual native test")
        scratch = os.environ.get("RELEASE_CACHE_ROOT", str(ROOT.parent))
        Path(scratch).mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="native-linker-test.", dir=scratch) as root:
            env = linker.configure_environment(env | {"RELEASE_CACHE_ROOT": root})
            linker.check_linker(env)
            self.assertEqual(list(Path(root).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
