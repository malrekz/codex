#!/usr/bin/env python3
"""Regress the safe-path import failure and preserve generator diagnostics."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
VERIFIER = ROOT / "patches/release/verify_prompt_inventory_contract.py"

INSTRUCT = r'''
use strict;
use warnings;
use File::Path qw(make_path);
my $output;
while (@ARGV) {
    my $arg = shift @ARGV;
    if ($arg eq '--output-root') { $output = shift @ARGV; }
    elsif ($arg eq '--repo-root') { shift @ARGV; }
    else { die "unexpected argument: $arg"; }
}
for my $part ('override-instructions', 'static-instructions') {
    make_path("$output/$part");
    open my $fh, '>:encoding(UTF-8)', "$output/$part/example.md" or die $!;
    print {$fh} "Instruction fixture\n";
    close $fh or die $!;
}
'''
CONFIG = r'''
import pathlib, sys
path = pathlib.Path(sys.argv[sys.argv.index('--output-file') + 1])
path.write_text('# Config fixture\n', encoding='utf-8')
'''


class InstructionInventoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="instruction test ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.scripts = self.repo / "scripts/release"
        self.scripts.mkdir(parents=True)
        (self.scripts / "instruct.pl").write_text(INSTRUCT, encoding="utf-8")
        (self.scripts / "config.py").write_text(CONFIG, encoding="utf-8")
        self.env = dict(os.environ) | {
            "PYTHONSAFEPATH": "1", "PYTHONWARNDEFAULTENCODING": "1",
            "PYTHONWARNINGS": "error::EncodingWarning",
        }
        self.cwd = self.root / "untrusted cwd"
        self.cwd.mkdir()

    def invoke(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-P", str(VERIFIER), "--repo-root", str(self.repo), *args],
                              env=self.env, cwd=self.cwd, encoding="utf-8", capture_output=True, check=False)

    def audit(self) -> None:
        for part in ("override-instructions", "static-instructions"):
            path = self.repo / ".mcr" / part
            path.mkdir(parents=True)
            (path / "example.md").write_text("Instruction fixture\n", encoding="utf-8")
        (self.repo / ".mcr/config.toml").write_text("# Config fixture\n", encoding="utf-8")

    def test_actual_config_generator_works_with_safe_path_and_encoding_errors(self) -> None:
        # Do not allow a same-named module in the caller's cwd/PYTHONPATH to win.
        (self.cwd / "release_contract.py").write_text('raise RuntimeError("untrusted import")\n', encoding="utf-8")
        output = self.root / "config.toml"
        result = subprocess.run([sys.executable, "-P", str(ROOT / "scripts/release/config.py"),
                                 "--repo-root", str(ROOT), "--output-file", str(output)],
                                env=self.env | {"PYTHONPATH": str(self.cwd)}, cwd=self.cwd,
                                encoding="utf-8", capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Source schema: codex-rs/core/config.schema.json", output.read_text(encoding="utf-8"))
        self.assertNotIn("EncodingWarning", result.stderr)

    def test_source_only_does_not_require_or_read_audit_exports(self) -> None:
        result = self.invoke("--source-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.repo / ".mcr").exists())
        self.audit()
        (self.repo / ".mcr/config.toml").write_bytes(b"\xffstale or non-text audit file")
        result = self.invoke("--source-only")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_source_only_does_not_suppress_generator_failures(self) -> None:
        (self.scripts / "config.py").write_text('import sys\nprint("underlying config failure", file=sys.stderr)\nsys.exit(17)\n', encoding="utf-8")
        result = self.invoke("--source-only")
        self.assertEqual(result.returncode, 1)
        self.assertIn("underlying config failure", result.stderr)
        self.assertIn("status 17", result.stderr)
        self.assertNotIn("CalledProcessError", result.stderr)

    def test_perl_generator_failure_diagnostics_are_preserved(self) -> None:
        (self.scripts / "instruct.pl").write_text('print STDERR "underlying Perl failure\\n"; exit 19;\n', encoding="utf-8")
        result = self.invoke("--source-only")
        self.assertEqual(result.returncode, 1)
        self.assertIn("underlying Perl failure", result.stderr)
        self.assertIn("status 19", result.stderr)

    def test_audit_check_still_detects_stale_content(self) -> None:
        self.audit()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.repo / ".mcr/config.toml").write_text("# stale\n", encoding="utf-8")
        result = self.invoke()
        self.assertEqual(result.returncode, 1)
        self.assertIn("stale file: .mcr/config.toml", result.stderr)

    def test_explicit_audit_root_and_source_only_are_mutually_exclusive(self) -> None:
        result = self.invoke("--source-only", "--artifacts-root", str(self.repo))
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot be combined", result.stderr)

    def test_empty_successful_generator_is_not_accepted(self) -> None:
        (self.scripts / "instruct.pl").write_text('exit 0;\n', encoding="utf-8")
        # The config fixture expects the generated parent; keep it deliberately
        # successful but nonproductive to exercise source-only output checks.
        (self.scripts / "config.py").write_text('pass\n', encoding="utf-8")
        result = self.invoke("--source-only")
        self.assertEqual(result.returncode, 1)
        self.assertIn("produced no override-instructions", result.stderr)


if __name__ == "__main__":
    unittest.main()
