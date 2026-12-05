#!/usr/bin/env python3
"""Exercise the real Debian queue against a selected base using disposable Git indexes.

No checkout, branch, real index, compiler, remote, or GitOps installation is
modified. These are patch integration tests, not Rust compilation tests.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_contract import extract_patch_targets, resolve_patch_series

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "patches/release"))
from verify_rust_release_source_contract import (
    RECURSION_LIMIT_LIBRARIES,
    verify_core_tool_runtime_adapter_signatures,
    verify_sampling_admission_preemption,
    verify_release_library_recursion_limits,
    verify_saved_prompt_module_boundaries,
)
SLASH_COMMAND = "codex-rs/tui/src/slash_command.rs"
SLASH_DISPATCH = "codex-rs/tui/src/chatwidget/slash_dispatch.rs"
REGISTRY = "codex-rs/core/src/tools/registry.rs"
EXEC_POLICY_PARSER = "codex-rs/execpolicy/src/parser.rs"


class ReleasePatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory(prefix="codex-patch-tests-")
        self.addCleanup(self.directory.cleanup)
        self.temp = Path(self.directory.name)
        # Inherited Git overrides must not select another index or repository.
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update({
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C",
        })
        self.head = self.git("rev-parse", "HEAD").stdout
        real_index = Path(os.fsdecode(self.git("rev-parse", "--git-path", "index").stdout).strip())
        if not real_index.is_absolute():
            real_index = ROOT / real_index
        self.real_index = real_index
        self.index_bytes = real_index.read_bytes() if real_index.exists() else None
        self.patches, _, _ = resolve_patch_series(
            ROOT / "debian/patches", ROOT / "debian/patches/series", strict=True,
        )
        self.assertTrue(self.patches, "the release queue must not be empty")
        self.target_paths = sorted({path for patch in self.patches for path in extract_patch_targets(patch)})
        self.source_before = self.source_snapshot()
        self.env["GIT_INDEX_FILE"] = str(self.temp / "index")
        base_ref = os.environ.get("RELEASE_PATCH_TEST_BASE_REF") or "HEAD"
        self.base_commit = os.fsdecode(
            self.git("rev-parse", "--verify", "--end-of-options", f"{base_ref}^{{commit}}").stdout
        ).strip()
        self.git("read-tree", self.base_commit)

    def tearDown(self) -> None:
        self.assertEqual(self.git("rev-parse", "HEAD").stdout, self.head)
        current = self.real_index.read_bytes() if self.real_index.exists() else None
        self.assertEqual(current, self.index_bytes, "the caller's index was changed")
        self.assertEqual(self.source_snapshot(), self.source_before, "the caller's source was changed")

    def source_snapshot(self) -> dict[str, tuple[int, bytes] | None]:
        snapshot = {}
        for relative in self.target_paths:
            path = ROOT / relative
            if path.is_symlink():
                snapshot[relative] = (path.lstat().st_mode, os.fsencode(os.readlink(path)))
            elif path.exists():
                snapshot[relative] = (path.stat().st_mode, hashlib.sha256(path.read_bytes()).digest())
            else:
                snapshot[relative] = None
        return snapshot

    def git(self, *args: str, success: bool = True) -> subprocess.CompletedProcess[bytes]:
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false", *args],
            cwd=ROOT, env=self.env, capture_output=True, check=False, timeout=60,
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        return result

    def apply(self, patch: Path, *, strict: bool = True, reverse: bool = False) -> None:
        flags = (["--whitespace=error-all"] if strict else []) + (["--reverse"] if reverse else [])
        self.git("apply", "--cached", "--check", *flags, "--", str(patch))
        self.git("apply", "--cached", *flags, "--", str(patch))

    def before_patch(self, prefix: str) -> Path:
        matches = [patch for patch in self.patches if patch.name.startswith(prefix)]
        self.assertEqual(len(matches), 1, f"expected exactly one patch starting with {prefix}")
        for patch in self.patches[:self.patches.index(matches[0])]:
            self.apply(patch)
        return matches[0]

    def test_gitops_and_strict_application_have_identical_reversible_trees(self) -> None:
        base = self.git("write-tree").stdout
        results = []
        for strict in (False, True):
            with self.subTest(strict=strict):
                for patch in self.patches:
                    self.apply(patch, strict=strict)
                results.append(self.git("write-tree").stdout)
                self.assertNotEqual(results[-1], base)
                for patch in reversed(self.patches):
                    self.apply(patch, strict=strict, reverse=True)
                self.assertEqual(self.git("write-tree").stdout, base)
        self.assertEqual(*results)

    def test_persistent_storage_uses_bounded_exclusive_host_rpc(self) -> None:
        self.apply(self.before_patch("0021-"))

        def source(path: str) -> bytes:
            return self.git("show", f":codex-rs/{path}").stdout

        common = source("app-server-protocol/src/protocol/common.rs")
        dispatcher = source("app-server/src/message_processor.rs")
        session = source("tui/src/app_server_session/fs.rs")
        for variant, method in (
            ("FsCreateFile", "fs/createFile"),
            ("FsReadBoundedFile", "fs/readBoundedFile"),
            ("FsEnsureDirectory", "fs/ensureDirectory"),
            ("FsRemoveFile", "fs/removeFile"),
            ("FsListBoundedDirectory", "fs/listBoundedDirectory"),
        ):
            with self.subTest(method=method):
                self.assertIn(f'{variant} => "{method}"'.encode(), common)
                self.assertIn(f"ClientRequest::{variant} {{ params, .. }}".encode(), dispatcher)
                self.assertIn(f"ClientRequest::{variant} {{".encode(), session)

        for module in ("project_goals.rs", "prompt_files.rs"):
            content = source(f"tui/src/{module}")
            for required in (
                b".fs_create_file_exclusive_path(",
                b".fs_read_bounded_file_path(",
                b".fs_ensure_directory_path(",
                b".fs_remove_file_path(",
                b".fs_list_bounded_directory_path(",
            ):
                self.assertIn(required, content, module)
            for unsafe_fallback in (
                b".fs_write_file_path(",
                b".fs_read_file_path(",
                b".fs_create_directory_all_path(",
                b".fs_remove_path(",
                b".fs_read_directory_path(",
                b".fs_get_metadata_path(",
            ):
                self.assertNotIn(unsafe_fallback, content, module)
        read = source("exec-server/src/local_file_system_read.rs")
        self.assertIn(b"file.take(max_bytes + 1)", read)
        self.assertIn(b"if metadata.len() > max_bytes", read)
        self.assertIn(b"if bytes.len() as u64 > max_bytes", read)
        unix = source("exec-server/src/no_follow/unix.rs")
        remove = unix.split(b"pub(super) async fn remove_file(", 1)[1].split(
            b"pub(super) async fn remove(", 1
        )[0]
        self.assertIn(b"AtFlags::SYMLINK_NOFOLLOW", remove)
        self.assertIn(b"unlinkat(&directory, &leaf, AtFlags::empty())", remove)
        self.assertNotIn(b"AtFlags::REMOVEDIR", remove)
        self.assertNotIn(b"fn fs_get_metadata_path(", session)
        self.assertNotIn(b"fn fs_read_directory_path(", session)

        protocol = source("app-server-protocol/src/protocol/v2/fs.rs")
        self.assertIn(b"MAX_PERSISTENT_DIRECTORY_ENTRIES: usize = 512", protocol)
        self.assertIn(b"pub entry_count: u32", protocol)
        no_follow = source("exec-server/src/no_follow/mod.rs")
        self.assertIn(b"if self.count >= self.max_entries", no_follow)
        self.assertIn(b"_cancel_on_drop = cancelled.clone().drop_guard()", no_follow)
        self.assertIn(b"rustix::fs::Dir::new(fd)", unix)
        windows = source("exec-server/src/no_follow/windows.rs")
        self.assertIn(b"FileFullDirectoryInfo", windows)
        self.assertIn(b"fn append_directory_batch(", windows)
        for module, name, menu in (
            ("project_goals.rs", "ProjectGoalSummary", "goal"),
            ("prompt_files.rs", "ProjectPromptSummary", "prompt"),
        ):
            content = source(f"tui/src/{module}")
            summary = content.split(f"struct {name} {{".encode(), 1)[1].split(b"}", 1)[0]
            self.assertNotIn(b"instructions:", summary)
            self.assertNotIn(b"content:", summary)
            self.assertIn(b"disabled_reason:", summary)
            self.assertIn(f"Result<Vec<{name}>>".encode(), content)
            action_module = "thread_goal_actions.rs" if menu == "goal" else "prompt_actions.rs"
            open_name = "open_thread_goal_menu" if menu == "goal" else "open_project_prompt_menu"
            action = source(f"tui/src/app/{action_module}")
            opening = action.split(f"fn {open_name}(".encode(), 1)[1].split(
                b"pub(super) async fn handle_project_", 1
            )[0]
            self.assertNotIn(b".await", opening)
            self.assertNotIn(b"list_server_", opening)
            self.assertNotIn(b".file_system()", opening)

    def test_library_recursion_limit_guard_checks_patched_roots(self) -> None:
        self.apply(self.before_patch("0014-"))
        for crate in RECURSION_LIMIT_LIBRARIES:
            relative = f"codex-rs/{crate}/src/lib.rs"
            target = self.temp / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.git("show", f":{relative}").stdout)
        errors: list[str] = []
        verify_release_library_recursion_limits(self.temp, errors)
        self.assertEqual(errors, [])

        core = self.temp / "codex-rs/core/src/lib.rs"
        original = core.read_text(encoding="utf-8")
        attr = f'#![recursion_limit = "{RECURSION_LIMIT_LIBRARIES["core"]}"]'
        self.assertIn(attr, original)
        for invalid in ("", '#![recursion_limit = "128"]', f"{attr}\n{attr}"):
            with self.subTest(invalid=invalid):
                core.write_text(original.replace(attr, invalid, 1), encoding="utf-8")
                errors = []
                verify_release_library_recursion_limits(self.temp, errors)
                self.assertEqual(len(errors), 1)
                self.assertIn("codex core library", errors[0])

    def test_plugin_ipc_and_tls_fixes_preserve_wire_and_dependency_contracts(self) -> None:
        patch = self.before_patch("0012-")
        unchanged_paths = (
            "codex-rs/plugin-host/src/framing.rs",
            "codex-rs/plugin-host/src/process.rs",
            "codex-rs/code-mode-runtime/Cargo.toml",
            "codex-rs/plugin-host/Cargo.toml",
            "codex-rs/tcp-tunnel/Cargo.toml",
            "codex-rs/Cargo.toml",
        )
        before = {
            path: self.git("show", f":{path}").stdout for path in unchanged_paths
        }
        self.apply(patch)
        for path, static_payload, owned_payload in (
            (
                "codex-rs/code-mode-runtime/src/ui/workers.rs",
                b"writer.send(Bytes::from_static(codex_plugin_host::READY))",
                b"writer.send(Bytes::from(bytes))",
            ),
            (
                "codex-rs/plugin-host/tests/fixtures/plugin_process.rs",
                b"output.send(Bytes::from_static(codex_plugin_host::READY))",
                b"output.send(Bytes::from(bytes))",
            ),
        ):
            with self.subTest(path=path):
                data = self.git("show", f":{path}").stdout
                self.assertIn(b"use tokio_util::bytes::Bytes;", data)
                self.assertIn(static_payload, data)
                self.assertIn(owned_payload, data)
        self.assertIn(
            b"expected.extend_from_slice(codex_plugin_host::READY);",
            self.git(
                "show", ":codex-rs/code-mode-runtime/src/ui/transport_tests.rs",
            ).stdout,
        )

        tls_patch = self.patches[self.patches.index(patch) + 1]
        self.assertTrue(tls_patch.name.startswith("0013-"))
        self.apply(tls_patch)
        for path in ("codex-rs/tcp-tunnel/src/lib.rs", "codex-rs/tcp-tunnel/src/http2_tests.rs"):
            with self.subTest(path=path):
                data = self.git("show", f":{path}").stdout
                self.assertIn(b"rustls::crypto::aws_lc_rs::default_provider()", data)
                self.assertNotIn(b"rustls::crypto::ring::default_provider()", data)
                self.assertIn(b"tls_config_with_roots(roots)", data)
        for path, original in before.items():
            with self.subTest(unchanged_path=path):
                self.assertEqual(self.git("show", f":{path}").stdout, original)

    def test_inference_scheduler_preserves_dependencies_and_durable_queue(self) -> None:
        patch = self.before_patch("0014-")
        self.apply(patch)
        sample = self.git("show", ":codex-rs/thread-manager-sample/src/main.rs").stdout
        self.assertIn(b"instruction_overrides: Default::default(),", sample)
        unchanged = (
            "codex-rs/Cargo.toml",
            "codex-rs/Cargo.lock",
            "codex-rs/core/Cargo.toml",
            "codex-rs/ext/queue/src/service.rs",
        )
        before = {path: self.git("show", f":{path}").stdout for path in unchanged}
        for patch in self.patches[self.patches.index(patch) + 1:]:
            self.apply(patch)
        client = self.git("show", ":codex-rs/core/src/client.rs").stdout
        scheduler = self.git(
            "show", ":codex-rs/core/src/client/inference_scheduler.rs"
        ).stdout
        tests = self.git(
            "show", ":codex-rs/core/src/client/inference_scheduler_tests.rs"
        ).stdout
        turn = self.git("show", ":codex-rs/core/src/session/turn.rs").stdout
        self.assertIn(b"mod inference_scheduler;", client)
        self.assertIn(b"track_provider_stream(self.stream, sampling_turn, self.admission)", client)
        self.assertIn(b"self.admit_class(class, preemption)", client)
        self.assertIn(b"open_model_response_with_preemption", turn)
        # Reuse the already fully patched disposable index; no extra queue
        # application or compiler invocation is needed for these guards.
        registry = self.git("show", f":{REGISTRY}").stdout.decode("utf-8")
        adapter = self.git(
            "show", ":codex-rs/core/src/tools/instruction_overrides.rs",
        ).stdout.decode("utf-8")
        errors: list[str] = []
        verify_core_tool_runtime_adapter_signatures(registry, adapter, errors)
        verify_sampling_admission_preemption(turn.decode("utf-8"), errors)
        self.assertEqual(errors, [])

        stale_cache = adapter.replace(
            "_schema_options: codex_tools::CodeModeSchemaOptions,\n"
            "        _catalog_format: codex_code_mode::ToolCatalogFormat,",
            "_limit: Option<usize>,",
            1,
        )
        self.assertNotEqual(stale_cache, adapter)
        errors = []
        verify_core_tool_runtime_adapter_signatures(registry, stale_cache, errors)
        self.assertTrue(any("cached_code_mode_definitions" in error for error in errors), errors)
        stale_hook = adapter.replace(
            "invocation: &ToolInvocation,\n        updated_input: Value,",
            "invocation: ToolInvocation,\n        updated_input: Value,",
            1,
        ).replace(
            ") -> Result<ToolPayload, FunctionCallError> {",
            ") -> Result<ToolInvocation, FunctionCallError> {",
            1,
        )
        self.assertNotEqual(stale_hook, adapter)
        errors = []
        verify_core_tool_runtime_adapter_signatures(registry, stale_hook, errors)
        self.assertTrue(any("with_updated_hook_input" in error for error in errors), errors)

        turn_source = turn.decode("utf-8")
        for indent, mailbox in ((20, "false"), (32, "*draining_for_mailbox")):
            with self.subTest(preemption_mailbox=mailbox):
                fields = (
                    f"{' ' * indent}worker_self_stop: false,\n"
                    f"{' ' * indent}mailbox_preempted: {mailbox},"
                )
                marker = turn_source.index("admission_preempted.load(Ordering::Relaxed)")
                if mailbox != "false":
                    marker = turn_source.index("admission_preempted.load(Ordering::Relaxed)", marker + 1)
                stale_turn = turn_source[:marker] + turn_source[marker:].replace(
                    fields, f"{' ' * indent}mailbox_preempted: {mailbox},", 1,
                )
                self.assertNotEqual(stale_turn, turn_source)
                errors = []
                verify_sampling_admission_preemption(stale_turn, errors)
                self.assertTrue(any("worker_self_stop: false" in error for error in errors), errors)
        config = self.git("show", ":codex-rs/config/src/inference.rs").stdout
        config_toml = self.git("show", ":codex-rs/config/src/config_toml.rs").stdout
        schema = self.git("show", ":codex-rs/config/src/schema.rs").stdout
        manager = self.git("show", ":codex-rs/core/src/thread_manager.rs").stdout
        session = self.git("show", ":codex-rs/core/src/session/session.rs").stdout
        memory = self.git("show", ":codex-rs/memories/write/src/runtime.rs").stdout
        sample = self.git("show", ":codex-rs/thread-manager-sample/src/main.rs").stdout
        self.assertIn(b"pub inference: Option<crate::inference::InferenceToml>", config_toml)
        self.assertIn(b"pub adaptive_priority: Option<AdaptivePriorityToml>", config)
        self.assertIn(b"add_inference_defaults(&mut schema)", schema)
        self.assertIn(b"config.inference,", manager)
        self.assertIn(b"InferenceScheduler::for_home", manager)
        self.assertIn(b"get::<crate::client::InferenceScheduler>()", session)
        self.assertIn(b"configure_model_client_inference(model_client)", memory)
        self.assertIn(b"inference: bootstrap.config_toml.resolve_inference()?", sample)
        self.assertIn(b"config.adaptive_priority_enabled()", scheduler)
        self.assertNotIn(b"std::env::", scheduler)
        self.assertNotIn(b"CODEX_INFERENCE_", scheduler)
        self.assertNotIn(b"CODEX_ADAPTIVE_PRIORITY", scheduler)
        self.assertIn(b"same_home_shares_one_startup_policy", tests)
        self.assertIn(b"default_policy_never_escalates_to_premium", tests)
        self.assertIn(b"weighted_fifo_admits_each_eligible_lane", tests)
        self.assertIn(b"provider_stream_releases_admission", tests)
        for path, original in before.items():
            with self.subTest(path=path):
                self.assertEqual(self.git("show", f":{path}").stdout, original)

    def test_prompt_rebase_preserves_every_existing_slash_command(self) -> None:
        patch = self.before_patch("0005-")
        before = self.git("show", f":{SLASH_COMMAND}").stdout
        self.apply(patch)
        after = self.git("show", f":{SLASH_COMMAND}").stdout
        prompt_lines = {b"    Prompt,\n"}
        before_without_prompt = b"".join(
            line
            for line in before.splitlines(keepends=True)
            if line not in prompt_lines and b"SlashCommand::Prompt" not in line
        )
        after_without_prompt = b"".join(
            line
            for line in after.splitlines(keepends=True)
            if line not in prompt_lines and b"SlashCommand::Prompt" not in line
        )
        self.assertEqual(after_without_prompt, before_without_prompt)
        self.assertIn(
            b'            SlashCommand::Prompt => "manage project prompts under $CODEX_HOME/.prompt/<project>",\n',
            after,
        )

    def test_prompt_modules_are_complete_before_compilation(self) -> None:
        self.apply(self.before_patch("0005-"))
        paths = (
            "codex-rs/tui/src/chatwidget/prompt_menu.rs",
            "codex-rs/tui/src/prompt_files.rs",
        )
        for relative in paths:
            target = self.temp / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.git("show", f":{relative}").stdout)
        errors: list[str] = []
        verify_saved_prompt_module_boundaries(self.temp, errors)
        self.assertEqual(errors, [])
        for relative in paths:
            with self.subTest(relative=relative):
                target = self.temp / relative
                original = target.read_text(encoding="utf-8")
                self.assertTrue(original.endswith("\n}\n"))
                target.write_text(original[:-2], encoding="utf-8")
                errors = []
                verify_saved_prompt_module_boundaries(self.temp, errors)
                self.assertEqual(len(errors), 1)
                self.assertIn("final top-level delimiter", errors[0])
                for invalid in ("", " \n\t\n"):
                    target.write_text(invalid, encoding="utf-8")
                    errors = []
                    verify_saved_prompt_module_boundaries(self.temp, errors)
                    self.assertEqual(len(errors), 1)
                    self.assertIn("final top-level delimiter", errors[0])
                target.write_text(original, encoding="utf-8")
        menu = self.temp / paths[0]
        original = menu.read_text(encoding="utf-8")
        menu.write_text(
            original.replace("\n}\n\nfn project_prompt_selection_action(", "\n\nfn project_prompt_selection_action(", 1),
            encoding="utf-8",
        )
        errors = []
        verify_saved_prompt_module_boundaries(self.temp, errors)
        self.assertEqual(len(errors), 1)
        self.assertIn("impl is not closed", errors[0])

    def test_stale_prompt_context_fails_atomically(self) -> None:
        patch = self.before_patch("0005-")
        data = patch.read_bytes()
        current = (
            b"         self.dispatch_command(cmd);\n"
            b"-        if cmd == SlashCommand::Goal {\n"
            b"+        if matches!(cmd, SlashCommand::Goal | SlashCommand::Prompt) {\n"
            b"             self.bottom_pane.drain_pending_submission_state();\n"
        )
        stale = (
            b"         self.dispatch_command(cmd);\n"
            b"-        if cmd == SlashCommand::Goal {\n"
            b"+        if matches!(cmd, SlashCommand::Goal | SlashCommand::Prompt) {\n"
            b"             self.bottom_pane.record_pending_slash_command_history();\n"
        )
        self.assertEqual(data.count(current), 1)
        candidate = self.temp / "stale-prompt.patch"
        candidate.write_bytes(data.replace(current, stale, 1))
        before = self.git("write-tree").stdout
        result = self.git("apply", "--cached", "--", str(candidate), success=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(SLASH_DISPATCH.encode(), result.stderr)
        self.assertEqual(self.git("write-tree").stdout, before)
        self.apply(patch)

    def test_build_patch_preserves_already_correct_upstream_registry(self) -> None:
        patch = self.before_patch("0006-")
        before = self.git("show", f":{REGISTRY}").stdout
        # Upstream owns the registry implementation; this patch must preserve
        # whatever registry contents the current base revision provides.
        self.assertNotIn(REGISTRY, extract_patch_targets(patch))
        self.apply(patch)
        self.assertEqual(self.git("show", f":{REGISTRY}").stdout, before)

    def test_allocative_and_starlark_pins_share_one_hashbrown_compatible_revision(self) -> None:
        patch = self.before_patch("0007-")
        revision = "84921dd4e8412c984e8acbf159fcfceddb25325c"
        data = patch.read_text(encoding="utf-8")
        for package in (
            "allocative",
            "allocative_derive",
            "starlark",
            "starlark_derive",
            "starlark_map",
            "starlark_syntax",
        ):
            self.assertIn(
                f'+{package} = {{ git = "https://github.com/facebook/buck2", '
                f'rev = "{revision}", package = "{package}" }}',
                data,
            )
        parser_before = self.git("show", f":{EXEC_POLICY_PARSER}").stdout
        self.assertIn(b"use starlark::values::list::UnpackList;", parser_before)
        self.apply(patch)
        parser_after = self.git("show", f":{EXEC_POLICY_PARSER}").stdout
        self.assertNotIn(b"UnpackList", parser_after)
        self.assertIn(b"pattern: &'v ListRef<'v>", parser_after)

    def test_rama_error_pin_keeps_alpha4_network_proxy_graph_coherent(self) -> None:
        patch = self.before_patch("0008-")
        data = patch.read_text(encoding="utf-8")
        self.assertIn(
            '+rama-error = { version = "=0.3.0-alpha.4" }',
            data,
        )
        self.apply(patch)

    def test_reintroduced_absorbed_hunk_fails_atomically(self) -> None:
        patch = self.before_patch("0006-")
        stale = (
            f"diff --git a/{REGISTRY} b/{REGISTRY}\n"
            f"--- a/{REGISTRY}\n+++ b/{REGISTRY}\n"
            "@@ -13,7 +13,6 @@\n"
            " use crate::session::session::Session;\n"
            " use crate::session::turn_context::TurnContext;\n"
            " use crate::tools::context::FunctionToolOutput;\n"
            "-use crate::tools::context::ToolCallSource;\n"
            " use crate::tools::context::ToolCallState;\n"
            " use crate::tools::context::ToolInvocation;\n"
            " use crate::tools::context::ToolOutput;\n"
        ).encode()
        candidate = self.temp / "stale-build.patch"
        candidate.write_bytes(patch.read_bytes() + b"\n" + stale)
        before = self.git("write-tree").stdout
        result = self.git("apply", "--cached", "--", str(candidate), success=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(REGISTRY.encode(), result.stderr)
        self.assertEqual(self.git("write-tree").stdout, before)
        self.apply(patch)


if __name__ == "__main__":
    unittest.main()
