#!/usr/bin/env python3
"""Exercise native dependency probes with real pkg-config and isolated .pc data.

The metadata fixtures contain no libraries and do not compile or link Rust.
"""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_build_deps as deps

HELPER = Path(__file__).with_name("linux_build_deps.py")


class PkgConfigEnvironmentTest(unittest.TestCase):
    def test_native_override_precedence_and_empty_values(self) -> None:
        for name in ("PKG_CONFIG", "PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR"):
            keys = (f"{name}_{deps.TARGET}", f"{name}_{deps.TARGET.replace('-', '_')}", f"HOST_{name}", name)
            for index in range(len(keys)):
                for value in ("", "/selected SDK/path;not-shell"):
                    with self.subTest(name=name, index=index, value=value):
                        inherited = {key: "/lower-priority" for key in keys[index:]}
                        inherited[keys[index]] = value
                        inherited[f"TARGET_{name}"] = "/wrong-build-kind"
                        original = dict(inherited)
                        self.assertEqual(deps.pkg_config_environment(inherited)[name], value)
                        self.assertEqual(inherited, original)

    def test_unspecified_variables_stay_unset(self) -> None:
        self.assertEqual(deps.pkg_config_environment({"PATH": "/bin"}), {"PATH": "/bin"})

    def test_timeout_fails_closed(self) -> None:
        stderr = io.StringIO()
        with patch.object(deps.subprocess, "run", side_effect=subprocess.TimeoutExpired("pkg-config", 30)):
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(deps.check_dependencies({}), 1)
        self.assertIn("could not run", stderr.getvalue())


class NativeDependenciesTest(unittest.TestCase):
    def setUp(self) -> None:
        tool = shutil.which("pkg-config")
        if tool is None:
            self.skipTest("pkg-config required for real version and search-path tests")
        self.tool = tool
        temporary = tempfile.TemporaryDirectory(prefix="codex native deps ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pc = self.root / "pkgconfig"
        self.pc.mkdir()
        self.empty = self.root / "empty"
        self.empty.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if "PKG_CONFIG" not in key and not key.startswith("PKGCONF")}
        self.env.update(PKG_CONFIG=tool, PKG_CONFIG_PATH="", PKG_CONFIG_LIBDIR=str(self.pc), LC_ALL="C")
        for module, minimum, _ in deps.DEPENDENCIES:
            self.write_pc(module, minimum or "99.0")

    def write_pc(self, module: str, version: str, extra: str = "") -> None:
        (self.pc / f"{module}.pc").write_text(
            f"Name: {module}\nDescription: metadata-only test fixture\nVersion: {version}\n"
            f"Libs:\nCflags:\n{extra}", encoding="utf-8")

    def probe(self, overrides: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-S", str(HELPER)], env=self.env | (overrides or {}),
                              encoding="utf-8", errors="backslashreplace", capture_output=True,
                              check=False, timeout=35)

    def test_supported_versions(self) -> None:
        for version in ("1.28", "1.28.0", "1.28.7", "1.30.0"):
            with self.subTest(version=version):
                for module, minimum, _ in deps.DEPENDENCIES:
                    if minimum:
                        self.write_pc(module, version)
                result = self.probe()
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_each_missing_library_is_reported(self) -> None:
        for module, minimum, package in deps.DEPENDENCIES:
            with self.subTest(module=module):
                (self.pc / f"{module}.pc").unlink()
                result = self.probe()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"required {module}", result.stderr)
                self.assertIn(f"install {package}", result.stderr)
                self.write_pc(module, minimum or "99.0")

    def test_each_old_gstreamer_library_is_rejected(self) -> None:
        for module, minimum, _ in deps.DEPENDENCIES:
            if not minimum:
                continue
            for version in ("1.26.10", "1.27.99"):
                with self.subTest(module=module, version=version):
                    self.write_pc(module, version)
                    result = self.probe()
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(f"required {module} >= 1.28", result.stderr)
                    self.write_pc(module, minimum)

    def test_missing_transitive_dependency_is_rejected(self) -> None:
        self.write_pc("gstreamer-app-1.0", "1.28", "Requires: missing-native-dependency\n")
        result = self.probe()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("missing-native-dependency", result.stderr)

    def test_all_missing_libraries_are_reported_together(self) -> None:
        result = self.probe({"PKG_CONFIG_LIBDIR": str(self.empty)})
        self.assertEqual(result.returncode, 1, result.stderr)
        for module, _, _ in deps.DEPENDENCIES:
            self.assertIn(f"required {module}", result.stderr)
        self.assertIn("both GStreamer development packages must be >= 1.28", result.stderr)

    def test_target_search_path_overrides_are_used_by_real_probes(self) -> None:
        for name in ("PKG_CONFIG_LIBDIR", "PKG_CONFIG_PATH"):
            for suffix in (deps.TARGET, deps.TARGET.replace("-", "_")):
                with self.subTest(name=name, suffix=suffix):
                    result = self.probe({"PKG_CONFIG_LIBDIR": str(self.empty),
                                         f"{name}_{suffix}": str(self.pc)})
                    self.assertEqual(result.returncode, 0, result.stderr)
        result = self.probe({"PKG_CONFIG_LIBDIR": str(self.empty),
                             "HOST_PKG_CONFIG_LIBDIR": str(self.pc)})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_target_tool_path_with_spaces_is_not_shell_split(self) -> None:
        tool = self.root / "pkg config with spaces"
        tool.symlink_to(self.tool)
        result = self.probe({"PKG_CONFIG": "/missing-default-pkg-config",
                             f"PKG_CONFIG_{deps.TARGET}": str(tool)})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_tools_fail_without_shell_execution(self) -> None:
        marker = self.root / "must-not-exist"
        for tool in ("", "/no-such-pkg-config", f"{self.tool}; touch {marker}"):
            with self.subTest(tool=tool):
                result = self.probe({"PKG_CONFIG": tool})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("could not run", result.stderr)
                self.assertFalse(marker.exists())

    def test_disabled_probes_do_not_report_success(self) -> None:
        for module in ("libcap", "alsa", "gstreamer-1.0", "gstreamer-app-1.0"):
            name = module.upper().replace("-", "_") + "_NO_PKG_CONFIG"
            with self.subTest(name=name):
                result = self.probe({name: ""})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f"{name} disables", result.stderr)


if __name__ == "__main__":
    unittest.main()
