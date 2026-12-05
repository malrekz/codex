#!/usr/bin/env python3
"""Full release workflow regression; Rust/Cargo/Bazel fixtures do NOT compile Codex.

Runs real patch reconciliation, Python/Perl generators, validators, ELF checks,
and publication. Only the small ELF fixture is actually linked (Clang + LLD).
All fake tool binaries and release payloads stay in an automatically removed
private directory. No network, registry edits, or host toolchain installation.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import linux_linker

ROOT = Path(__file__).resolve().parents[2]
TOOL = r'''
import json, os, pathlib, shutil, sys
for fd in pathlib.Path('/proc/self/fd').iterdir():
    try:
        assert not os.readlink(fd).endswith('/.checkout.lock'), 'compiler inherited workspace lock'
    except FileNotFoundError:
        pass
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
if args == ['--version']:
    print(name + ' 1.95.0 (release fixture)')
    sys.exit(0)
if name == 'rustc' and args == ['-vV']:
    print('rustc 1.95.0\nrelease: 1.95.0\nhost: x86_64-unknown-linux-gnu')
    sys.exit(0)
keys = ('RUSTC', 'RUSTUP_TOOLCHAIN', 'CARGO_ENCODED_RUSTFLAGS',
        'CARGO_PROFILE_RELEASE_CODEGEN_UNITS', 'CARGO_PROFILE_RELEASE_LTO',
        'CARGO_PROFILE_RELEASE_OPT_LEVEL', 'CARGO_INCREMENTAL',
        'PYTHONSAFEPATH', 'RELEASE_LINKER', 'CARGO_TARGET_DIR')
with open(os.environ['FIXTURE_LOG'], 'a', encoding='utf-8') as stream:
    stream.write(json.dumps({'tool': name, 'args': args, 'cwd': os.getcwd(),
                            'env': {key: os.environ.get(key) for key in keys}}) + '\n')
if name == 'sccache':
    sys.exit(0)
if name == 'pkg-config':
    assert args[:2] == ['--print-errors', '--exists']
    if os.environ.get('FIXTURE_NATIVE_FAILURE') == '1' and args[-1] == 'gstreamer-1.0 >= 1.28':
        print('deliberate GStreamer fixture failure', file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
if name == 'rustc' and '--print' in args:
    print('target_feature="sse2"\ntarget_feature="avx2"\ntarget_arch="x86_64"')
    sys.exit(0)
if name == 'rustc' and '-o' in args:
    shutil.copy2(os.environ['FIXTURE_ELF'], args[args.index('-o') + 1])
    sys.exit(0)
if name == 'cargo' and args[0] == 'run':
    # Copy the fixture schema for the fake schema-generator invocation. This
    # exercises release ordering without compiling or executing Rust.
    output = pathlib.Path(args[args.index('--out') + 1])
    shutil.copy2(os.environ['FIXTURE_SCHEMA'], output)
    sys.exit(0)
if name == 'cargo' and args[0] == 'test':
    # Minimal synthetic schema exporter fixture, not a real protocol artifact.
    assert args[-3:] == ['--exact', '--ignored', 'schema_fixtures_tests::write_schema_fixtures_from_env']
    assert int(args[args.index('--jobs') + 1]) >= 1
    schema = pathlib.Path(os.environ['CODEX_APP_SERVER_SCHEMA_ROOT'])
    mode = os.environ['CODEX_APP_SERVER_SCHEMA_EXPERIMENTAL']
    if mode == '1' and os.environ.get('FIXTURE_SCHEMA_FAILURE') == '1':
        print('deliberate schema exporter failure', file=sys.stderr)
        sys.exit(101)
    files = {}
    if mode == '0':
        methods = {
            'fs/createFile': 'FsCreateFile',
            'fs/readBoundedFile': 'FsReadBoundedFile',
            'fs/ensureDirectory': 'FsEnsureDirectory',
            'fs/removeFile': 'FsRemoveFile',
            'fs/listBoundedDirectory': 'FsListBoundedDirectory',
        }
        files.update({
            'json/ClientRequest.json': json.dumps({'enum': list(methods)}).encode('utf-8'),
            'typescript/ClientRequest.ts': ' | '.join(json.dumps(method) for method in methods).encode('utf-8'),
        })
        for type_name in methods.values():
            for suffix in ('Params', 'Response'):
                files[f'json/v2/{type_name}{suffix}.json'] = b'{}'
                files[f'typescript/v2/{type_name}{suffix}.ts'] = b'// fixture'
    else:
        assert mode == '1'
    label = 'stable' if mode == '0' else 'experimental'
    files[f'precomputed/app-server-exports-{label}.json.zst'] = bytes.fromhex('28 b5 2f fd') + b'fixture'
    for relative, data in files.items():
        path = schema / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    sys.exit(0)
if name == 'cargo' and args[0] in ('metadata', 'fetch'):
    sys.exit(0)
if name == 'cargo' and args[0] == 'build':
    if os.environ.get('FIXTURE_BUILD_FAILURE') == '1':
        print('deliberate cargo fixture failure', file=sys.stderr)
        sys.exit(101)
    target = args[args.index('--target') + 1]
    output = pathlib.Path(os.environ['CARGO_TARGET_DIR']) / target / 'release'
    output.mkdir(parents=True, exist_ok=True)
    for index, argument in enumerate(args):
        if argument == '--bin':
            shutil.copy2(os.environ['FIXTURE_ELF'], output / args[index + 1])
    sys.exit(0)
sys.exit('unexpected fixture invocation: ' + repr([name, *args]))
'''
RUSTUP = r'''
import os, pathlib, sys
assert sys.argv[1:4] == ['which', '--toolchain', '1.95.0-x86_64-unknown-linux-gnu']
assert os.environ['RUSTUP_AUTO_INSTALL'] == '0'
print(pathlib.Path(os.environ['FIXTURE_TOOLS']) / sys.argv[4])
'''


# This ELF fixture only copies the reconciled schema for --out. It does not
# implement the Rust schema generator and is never a production release binary.
ELF_SOURCE = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc != 3 || strcmp(argv[1], "--out") != 0) return 0;
    const char *schema = getenv("FIXTURE_SCHEMA");
    if (!schema) return 2;
    FILE *input = fopen(schema, "rb");
    if (!input) return 3;
    FILE *output = fopen(argv[2], "wb");
    if (!output) { fclose(input); return 4; }
    int byte, failed = 0;
    while ((byte = fgetc(input)) != EOF) {
        if (fputc(byte, output) == EOF) { failed = 1; break; }
    }
    failed |= ferror(input) != 0;
    failed |= fclose(input) != 0;
    failed |= fclose(output) != 0;
    return failed;
}
"""

# Exercise the real release shell pipeline without claiming to evaluate
# Starlark or run Rust actions. All returned outputs are the C ELF fixture.
BAZEL = r"""
import hashlib, json, os, pathlib, shutil, subprocess, sys
for fd in pathlib.Path('/proc/self/fd').iterdir():
    try:
        assert not os.readlink(fd).endswith('/.checkout.lock'), 'Bazel inherited workspace lock'
    except FileNotFoundError:
        pass
args = sys.argv[1:]
if args == ['--version']:
    print('bazel ' + os.environ['FIXTURE_BAZEL_VERSION'])
    sys.exit(0)
assert args[0].startswith('--output_user_root=')
verb = args[1]
with open(os.environ['FIXTURE_LOG'], 'a', encoding='utf-8') as stream:
    stream.write(json.dumps({'tool': 'bazel', 'args': args, 'cwd': os.getcwd()}) + '\n')
# Model Bazel's workspace-path-derived output base, not a fixed fixture path
# that would hide accidental reintroduction of per-build checkout directories.
base = pathlib.Path(args[0].split('=', 1)[1]) / hashlib.md5(os.fsencode(os.getcwd())).hexdigest()
execution_root = base / 'execroot/codex'
if verb == 'info':
    print({'execution_root': execution_root, 'output_base': base}[args[2]])
    sys.exit(0)
assert verb in ('build', 'cquery'), args
assert args[-1] == '//bazel/release:release-binaries'
assert '--config=release-linux' in args
assert '--compilation_mode=opt' in args
assert any(arg.startswith('--@rules_rust//rust/settings:extra_rustc_flag=-Ctarget-cpu=') for arg in args)
assert os.getcwd() != os.environ['FIXTURE_REPO']
if os.environ.get('FIXTURE_BAZEL_FAILURE') == verb:
    sys.exit('deliberate Bazel ' + verb + ' failure')
root = pathlib.Path.cwd()
sys.path.insert(0, str(root / 'patches/release'))
from verify_release_bin_contract import read_bazel_release_labels
labels = read_bazel_release_labels(root)
outputs = ['bazel-out/x86_64-opt/bin/' + label[2:].replace(':', '/') for label in labels]
if verb == 'build':
    # Execute the actual configured status producer inside the reconciled tree.
    status_options = [line.split('=', 1)[1] for line in (root / '.bazelrc').read_text(encoding='utf-8').splitlines()
                      if line.startswith('build --workspace_status_command=')]
    assert len(status_options) == 1, status_options
    status = subprocess.check_output(status_options, encoding='utf-8')
    pathlib.Path(os.environ['FIXTURE_BAZEL_STATUS']).write_text(status, encoding='utf-8')
    shutil.copy2(root / 'codex-rs/core/config.schema.json', os.environ['FIXTURE_SCHEMA'])
    for output in outputs:
        path = execution_root / output
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(os.environ['FIXTURE_ELF'], path)
else:
    assert '--output=files' in args
    if os.environ.get('FIXTURE_BAZEL_OUTPUT_MODE') == 'missing':
        outputs.pop()
    print('\n'.join(outputs))
"""


def command(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
    # Agent test harnesses have a hard two-minute bound. Production release
    # commands do not use this helper and are not subject to this timeout.
    return subprocess.run(args, encoding='utf-8', errors='backslashreplace',
                          capture_output=True, check=False, timeout=120, **kwargs)


class BuildPipelineTest(unittest.TestCase):
    def test_publication_options_and_failure_with_actual_release_scripts(self) -> None:
        host_env = {'PATH': os.environ.get('PATH', os.defpath), 'RELEASE_LINKER': 'lld'}
        if not linux_linker.find_tool('clang', host_env, versioned=True) or not linux_linker.find_tool('ld.lld', host_env, versioned=True):
            self.skipTest('Clang and LLD required to link the non-Rust ELF fixture')
        scratch = Path(os.environ.get('RELEASE_CACHE_ROOT', str(ROOT.parent)))
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='release-pipeline.', dir=scratch) as temporary:
            self.exercise(Path(temporary), host_env)

    def exercise(self, root: Path, host_env: dict[str, str]) -> None:
        repo, cache, output = (root / name for name in ('repo', 'cache', 'output'))
        result = command(['git', 'clone', '--quiet', '--shared', str(ROOT), str(repo)])
        self.assertEqual(result.returncode, 0, result.stderr)
        # Include uncommitted protected maintenance changes when run during
        # development; never copy changes in the upstream source tree.
        for name in ('AGENTS.md', 'scripts/release', 'patches/release', 'debian', 'bazel'):
            shutil.copytree(ROOT / name, repo / name, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('Makefile', '.bazelrc'):
            shutil.copy2(ROOT / name, repo / name)
        tools = root / 'tools'
        tools.mkdir()
        for name, body in [('rustup', RUSTUP), ('cargo', TOOL), ('rustc', TOOL), ('rustdoc', TOOL),
                           ('sccache', TOOL), ('pkg-config', TOOL)]:
            path = tools / name
            path.write_text(f'#!{sys.executable} -S\n' + body, encoding='utf-8')
            path.chmod(0o755)
        # Helpers use only the standard library. Avoid unrelated site hooks in
        # the test runner environment; safe-path and encoding policy stay on.
        (tools / 'python3').write_text(
            '#!/bin/sh\nexec ' + shlex.quote(sys.executable) + ' -S "$@"\n', encoding='utf-8')
        (tools / 'python3').chmod(0o755)
        selection = linux_linker.select_linker(host_env)
        elf = root / 'non-rust-fixture'
        source = root / 'fixture.c'
        source.write_text(ELF_SOURCE, encoding='utf-8')
        fixture_schema = root / 'fixture-schema.json'
        shutil.copy2(ROOT / 'codex-rs/core/config.schema.json', fixture_schema)
        result = command([str(selection['driver']), f"--ld-path={selection['linker']}",
                          str(source), '-o', str(elf)])
        self.assertEqual(result.returncode, 0, result.stderr)
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(('CARGO_', 'RUST', 'RELEASE_', 'SCCACHE_', 'V8_', 'FIXTURE_'))
               and 'PKG_CONFIG' not in key and not key.startswith('PKGCONF')
               and key not in ('STABLE_GIT_COMMIT', 'GITHUB_SHA')}
        env.update(PATH=str(tools) + os.pathsep + host_env['PATH'],
                   FIXTURE_TOOLS=str(tools), FIXTURE_ELF=str(elf), FIXTURE_LOG=str(root / 'calls.jsonl'),
                   PYTHONSAFEPATH='1', PYTHONWARNDEFAULTENCODING='1', PYTHONWARNINGS='error::EncodingWarning',
                   RELEASE_CLANG=str(selection['driver']), RELEASE_LINKER_PATH=str(selection['linker']),
                   RUSTUP_TOOLCHAIN='nightly', RELEASE_LINKER='lld', CODEX_REPO_ROOT='/untrusted/ambient',
                   FIXTURE_SCHEMA=str(fixture_schema),
                   RUSTY_V8_ARCHIVE=str(root / 'unused-v8-archive'),
                   RUSTY_V8_SRC_BINDING_PATH=str(root / 'unused-v8-binding'))
        args = [str(repo / 'scripts/release/build-codex.sh'), '--comp', 'cargo', '--base-ref', 'HEAD',
                '--toolchain', '1.95.0',
                '--version', '0.159.0', '--cache-root', str(cache), '--build-root', str(output),
                '--target-cpu', 'skylake', '--linker', 'lld']
        original = command(['git', '-C', str(repo), 'diff', '--', 'codex-rs']).stdout
        # The real entry point must reject missing native inputs before any
        # toolchain probe, reconciliation, or publication (Cargo and both modes).
        for backend in ('cargo', 'both'):
            failed_args = list(args)
            failed_args[failed_args.index('--comp') + 1] = backend
            result = command(failed_args, env=env | {'FIXTURE_NATIVE_FAILURE': '1'})
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('deliberate GStreamer fixture failure', result.stderr)
            self.assertIn('libgstreamer-plugins-base1.0-dev', result.stderr)
            self.assertEqual(list(cache.glob('checkout.*')), [])
            self.assertEqual(list(output.iterdir()), [])
        records = [json.loads(line) for line in (root / 'calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertTrue(records)
        self.assertEqual({record['tool'] for record in records}, {'pkg-config'})
        # Bazel supplies a separate native SDK: reach its tool validation even
        # when the Cargo native-library fixture is deliberately unavailable.
        bazel_version = (repo / '.bazelversion').read_text(encoding='utf-8').strip()
        bazel = cache / 'bazel/toolchain' / bazel_version / 'bazel'
        bazel.parent.mkdir(parents=True)
        bazel.write_text('#!/bin/sh\necho "deliberate Bazel validation stop" >&2\nexit 1\n', encoding='utf-8')
        bazel.chmod(0o755)
        bazel_args = args[:-2]  # --linker is a Cargo-only option.
        bazel_args[bazel_args.index('--comp') + 1] = 'bazel'
        result = command(bazel_args, env=env | {'FIXTURE_NATIVE_FAILURE': '1'})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('deliberate Bazel validation stop', result.stderr)
        self.assertNotIn('GStreamer fixture failure', result.stderr)
        self.assertEqual(len((root / 'calls.jsonl').read_text(encoding='utf-8').splitlines()), len(records))
        checkout = cache / 'checkout'
        patch_file = repo / 'debian/patches/0003-memory-preserve-migration-history-and-harden-owned-m.patch'
        patch_original = patch_file.read_bytes()
        original_comment = b'+//! Fork-owned, append-only memory migrations in an independent ledger.'
        changed_comment = b'+//! Fork-owned, append-only memory migrations in a separate ledger.'
        self.assertIn(original_comment, patch_original)
        stamps = {}
        inode = None
        sentinels = []
        manifests = []
        for units in ('1', '4'):
            if units == '4':
                # Modify only the patch in the active source overlay. Reset and
                # reapply must update that input without retouching other inputs.
                patch_file.write_bytes(patch_original.replace(original_comment, changed_comment))
                (checkout / 'discard-me').write_bytes(b'stale untracked input')
                # Exercise the user's commit/push workflow using a local remote,
                # then inject a stale backlink independently of those operations.
                for git_args in (
                    ['add', 'scripts/release', 'patches/release', 'debian', 'bazel', '.bazelrc', 'Makefile'],
                    ['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                     'commit', '-qm', 'release overlay update'],
                    ['init', '--bare', '-q', str(root / 'remote.git')],
                    ['push', str(root / 'remote.git'), 'HEAD:refs/heads/release'],
                ):
                    committed = command(['git', '-C', str(repo), *git_args])
                    self.assertEqual(committed.returncode, 0, committed.stderr)
                admin = Path(command(['git', '-C', str(checkout), 'rev-parse',
                                      '--absolute-git-dir']).stdout.strip())
                (admin / 'gitdir').write_text(str(cache / 'previous-checkout/.git') + '\n', encoding='utf-8')
            result = command(args + ['--cargo-codegen-units', units], env=env)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn('EncodingWarning', result.stderr)
            published = (output / 'latest').resolve(strict=True)
            manifest = json.loads((published / 'build-manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['cargo_linker']['backend'], 'lld')
            self.assertEqual(manifest['cargo_profile_codegen_units'], units)
            self.assertEqual(manifest['cargo_profile_opt_level'], '3')
            self.assertEqual(manifest['cargo_profile_lto'], 'thin')
            self.assertEqual(manifest['cargo_incremental'], '0')
            self.assertEqual(manifest['target_cpu'], 'skylake')
            self.assertEqual(manifest['rust_target_features'], 'avx2,sse2')
            self.assertEqual(manifest['target'], linux_linker.TARGET)
            self.assertIn('codex', manifest['release_bins'])
            self.assertTrue((published / 'codex.tar.gz').is_file())
            self.assertEqual(list(cache.glob('checkout.*')), [])
            self.assertTrue((checkout / '.git').is_file())
            if units == '1':
                inode = checkout.stat().st_ino
                for backend_cache in ('target', 'bazel'):
                    sentinel = cache / backend_cache / 'reuse-sentinel'
                    sentinel.write_bytes(b'compiler cache must survive')
                    sentinels.append(sentinel)
            else:
                self.assertIn('Repairing same-repository release worktree path links', result.stderr)
                self.assertNotEqual(checkout.stat().st_ino, inode)
                inode = checkout.stat().st_ino
                self.assertFalse((checkout / 'discard-me').exists())
                memory = checkout / 'codex-rs/state/src/memory_hardening.rs'
                self.assertIn(changed_comment[1:], memory.read_bytes())
                for sentinel in sentinels:
                    self.assertEqual(sentinel.read_bytes(), b'compiler cache must survive')
            manifests.append(manifest)
        patch_file.write_bytes(patch_original)
        self.assertNotEqual(manifests[0]['build_options_sha256'], manifests[1]['build_options_sha256'])
        self.assertEqual(len(list(output.glob('*/build-manifest.json'))), 3)  # two outputs plus latest symlink
        latest = (output / 'latest').readlink()
        result = command(args, env=env | {'FIXTURE_NATIVE_FAILURE': '1'})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual((output / 'latest').readlink(), latest)
        self.assertEqual(list(cache.glob('checkout.*')), [])
        result = command(args, env=env | {'FIXTURE_SCHEMA_FAILURE': '1'})
        self.assertEqual(result.returncode, 101, result.stdout + result.stderr)
        self.assertIn('deliberate schema exporter failure', result.stderr)
        self.assertEqual((output / 'latest').readlink(), latest)
        self.assertEqual(list((checkout / 'codex-rs/app-server-protocol').glob('.release-schema-*')), [])
        result = command(args, env=env | {'FIXTURE_BUILD_FAILURE': '1'})
        self.assertEqual(result.returncode, 101, result.stdout + result.stderr)
        self.assertIn('deliberate cargo fixture failure', result.stderr)
        self.assertEqual((output / 'latest').readlink(), latest)
        self.assertEqual(list(cache.glob('checkout.*')), [])
        self.assertEqual(command(['git', '-C', str(repo), 'diff', '--', 'codex-rs']).stdout, original)
        records = [json.loads(line) for line in (root / 'calls.jsonl').read_text(encoding='utf-8').splitlines()]
        for record in records:
            if record['tool'] != 'cargo':
                continue
            flags = record['env']['CARGO_ENCODED_RUSTFLAGS'].split('\x1f')
            self.assertEqual(sum(flag.startswith('-Ctarget-cpu=') for flag in flags), 1)
            self.assertEqual(sum(flag.startswith('-Clink-arg=--ld-path=') for flag in flags), 1)
            self.assertEqual(record['env']['RUSTUP_TOOLCHAIN'], '1.95.0-x86_64-unknown-linux-gnu')
            self.assertEqual(record['env']['PYTHONSAFEPATH'], '1')
            self.assertNotIn('--locked', record['args'])
            self.assertEqual(record['env']['CARGO_TARGET_DIR'], str(cache / 'target'))
            manifest_arg = record['args'][record['args'].index('--manifest-path') + 1]
            manifest_path = Path(manifest_arg)
            if not manifest_path.is_absolute():
                manifest_path = Path(record['cwd']) / manifest_path
            self.assertEqual(manifest_path, checkout / 'codex-rs/Cargo.toml')
        self.assertTrue(any(record['tool'] == 'cargo' and record['args'][0] == 'test'
                            and 'schema_fixtures_tests::write_schema_fixtures_from_env' in record['args']
                            for record in records))

        # Unlike the tool-validation stop above, exercise successful Bazel and
        # both-backend publication, output resolution, and later failure paths.
        bazel.write_text(f'#!{sys.executable} -S\n' + BAZEL, encoding='utf-8')
        bazel.chmod(0o755)
        bazel_env = env | {
            'FIXTURE_BAZEL_VERSION': bazel_version,
            'FIXTURE_BAZEL_STATUS': str(root / 'workspace-status.txt'),
            'FIXTURE_SCHEMA': str(root / 'fixture-schema.json'),
            'FIXTURE_REPO': str(repo),
        }
        start = len(records)
        # A missing reverse link must also recover in the Bazel-only path.
        # Do not call repository-wide Git repair or replace the stable workspace.
        (admin / 'gitdir').unlink()
        # A Bazel-only build must not probe Cargo's system GStreamer packages.
        result = command(bazel_args + ['--jobs', '2'],
                         env=bazel_env | {'FIXTURE_NATIVE_FAILURE': '1'})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Repairing same-repository release worktree path links', result.stderr)
        published = (output / 'latest').resolve(strict=True)
        manifest = json.loads((published / 'build-manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['artifact_backend'], 'bazel')
        self.assertEqual(manifest['backends'], ['bazel'])
        self.assertEqual(manifest['target'], linux_linker.TARGET)
        self.assertEqual(manifest['target_cpu'], 'skylake')
        self.assertEqual(manifest['bazel_release_config'], 'release-linux')
        self.assertEqual(manifest['bazel_rust_lto'], 'thin')
        self.assertIsNone(manifest['cargo_linker'])
        self.assertIsNone(manifest['rust_toolchain'])
        self.assertEqual((root / 'workspace-status.txt').read_text(encoding='utf-8'),
                         'STABLE_GIT_COMMIT ' + manifest['base_commit'] + '\n')
        self.assertEqual((published / 'config.schema.json').read_bytes(),
                         (root / 'fixture-schema.json').read_bytes())
        records = [json.loads(line) for line in (root / 'calls.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual({record['tool'] for record in records[start:]}, {'bazel'})
        build, query = records[start:start + 2]
        self.assertEqual((build['args'][1], query['args'][1]), ('build', 'cquery'))
        self.assertIn('--jobs=2', build['args'])
        build_flags = [arg for arg in build['args'][2:-1] if not arg.startswith('--jobs=')]
        query_flags = [arg for arg in query['args'][2:-1] if arg != '--output=files']
        self.assertEqual(build_flags, query_flags)
        self.assertEqual(list(cache.glob('checkout.*')), [])
        self.assertNotEqual(checkout.stat().st_ino, inode)
        inode = checkout.stat().st_ino
        for record in records[start:]:
            self.assertEqual(record['cwd'], str(checkout))
        expected_base = cache / 'bazel/output-user-root' / hashlib.md5(os.fsencode(checkout)).hexdigest()
        self.assertTrue(expected_base.is_dir())
        latest = (output / 'latest').readlink()
        archive = (published / 'codex.tar.gz').read_bytes()
        with (cache / '.checkout.lock').open('r+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for mode in ('cargo', 'bazel', 'both'):
                conflict_args = list(bazel_args)
                conflict_args[conflict_args.index('--comp') + 1] = mode
                result = command(conflict_args, env=bazel_env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('another release operation', result.stderr)
                self.assertNotIn('Reconciling release overlay', result.stderr)
                self.assertEqual((output / 'latest').readlink(), latest)
                self.assertEqual((published / 'codex.tar.gz').read_bytes(), archive)
                self.assertEqual(checkout.stat().st_ino, inode)
        for failure_env, diagnostic in (
            ({'FIXTURE_BAZEL_FAILURE': 'build'}, 'deliberate Bazel build failure'),
            ({'FIXTURE_BAZEL_FAILURE': 'cquery'}, 'deliberate Bazel cquery failure'),
            ({'FIXTURE_BAZEL_OUTPUT_MODE': 'missing'}, 'missing executable'),
        ):
            with self.subTest(bazel_failure=failure_env):
                previous_inode = inode
                result = command(bazel_args, env=bazel_env | failure_env)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual((output / 'latest').readlink(), latest)
                self.assertEqual((published / 'codex.tar.gz').read_bytes(), archive)
                self.assertEqual(list(cache.glob('checkout.*')), [])
                self.assertNotEqual(checkout.stat().st_ino, previous_inode)
                inode = checkout.stat().st_ino
        # Deleting an overlay-owned package must fail after reconciliation,
        # before the Bazel build command, and leave the last release intact.
        build_info = repo / 'bazel/build-info/BUILD.bazel'
        saved = build_info.read_bytes()
        build_info.unlink()
        try:
            previous_inode = inode
            result = command(bazel_args, env=bazel_env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('missing local Bazel package for //bazel/build-info', result.stderr)
            self.assertNotIn('INFO: Building Bazel release target', result.stderr)
            self.assertEqual((output / 'latest').readlink(), latest)
            self.assertEqual((published / 'codex.tar.gz').read_bytes(), archive)
            self.assertEqual(list(cache.glob('checkout.*')), [])
            self.assertNotEqual(checkout.stat().st_ino, previous_inode)
            inode = checkout.stat().st_ino
        finally:
            build_info.write_bytes(saved)
        # A failed patch must leave the shared checkout recoverable. The next
        # successful run starts from base, not the partially applied patch stack.
        patch_file.write_bytes(patch_original.replace(original_comment, b'INVALID PATCH LINE'))
        try:
            previous_inode = inode
            result = command(bazel_args, env=bazel_env)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('INFO: Building Bazel release target', result.stderr)
            self.assertEqual((output / 'latest').readlink(), latest)
            self.assertEqual((published / 'codex.tar.gz').read_bytes(), archive)
            self.assertNotEqual(checkout.stat().st_ino, previous_inode)
            inode = checkout.stat().st_ino
        finally:
            patch_file.write_bytes(patch_original)
        both_args = list(args)
        both_args[both_args.index('--comp') + 1] = 'both'
        previous_inode = inode
        result = command(both_args, env=bazel_env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads(((output / 'latest') / 'build-manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['backends'], ['bazel', 'cargo'])
        self.assertEqual(manifest['artifact_backend'], 'cargo')
        self.assertNotEqual(checkout.stat().st_ino, previous_inode)
        inode = checkout.stat().st_ino
        self.assertTrue(expected_base.is_dir())
        for sentinel in sentinels:
            self.assertEqual(sentinel.read_bytes(), b'compiler cache must survive')
        self.assertEqual(len(command(['git', '-C', str(repo), 'worktree', 'list', '--porcelain']).stdout.split('worktree ')) - 1, 2)
        self.assertEqual(list(cache.glob('checkout.*')), [])
        # Losing this linked-worktree registration must preserve its contents,
        # then run both backends at the same fixed path with all caches intact.
        previous_gitfile = (checkout / '.git').read_bytes()
        previous_inode = inode
        shutil.rmtree(admin)
        result = command(both_args, env=bazel_env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('original checkout and gitfile preserved under', result.stderr)
        backups = list(cache.glob('checkout.recovery.*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / 'checkout').stat().st_ino, previous_inode)
        self.assertEqual((backups[0] / 'original.gitfile').read_bytes(), previous_gitfile)
        self.assertFalse((backups[0] / 'checkout/.git').exists())
        self.assertNotEqual(checkout.stat().st_ino, inode)
        self.assertTrue(expected_base.is_dir())
        for sentinel in sentinels:
            self.assertEqual(sentinel.read_bytes(), b'compiler cache must survive')
        self.assertEqual(len(command(['git', '-C', str(repo), 'worktree', 'list', '--porcelain']).stdout.split('worktree ')) - 1, 2)
        self.assertEqual(command(['git', '-C', str(repo), 'diff', '--', 'codex-rs']).stdout, original)


if __name__ == '__main__':
    unittest.main()
