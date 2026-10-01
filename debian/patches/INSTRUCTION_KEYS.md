# Registered instruction override selectors

All keys below are relative to `[instruction_overrides]`. Values are file paths,
not prompt bodies. Audit export locations are relative to `.mcr/override-instructions/`.
Catalog text wins by default unless that selector is explicitly configured.

| Key | Audit export | Default reference / classification |
|---|---|---|
| `system_instructions_file` | `system.md` | codex-rs/models-manager/prompt.md |
| `developer_instructions_file` | `developer.md` | Operator-authored placeholder |
| `operator_instructions_file` | `operator.md` | Operator-authored placeholder |
| `compact_instructions_file` | `compact.md` | codex-rs/prompts/templates/compact/prompt.md |
| `persistent_instructions_file` | `persistent.md` | codex-rs/prompts/templates/persistent_mode.md |
| `content_filter_guidance_instructions_file` | `content_filter_guidance.md` | codex-rs/prompts/src/model_messages.rs :: CONTENT_FILTER_GUIDANCE |
| `models.base_instructions_file` | `models/base.md` | codex-rs/models-manager/prompt.md |
| `personality.custom_instructions_file` | `personality/custom.md` | Operator-authored placeholder |
| `modes.default_instructions_file` | `modes/default.md` | codex-rs/collaboration-mode-templates/templates/default.md |
| `modes.plan_instructions_file` | `modes/plan.md` | codex-rs/collaboration-mode-templates/templates/plan.md |
| `permissions.approval_policy_never_instructions_file` | `permissions/approval_policy_never.md` | codex-rs/prompts/templates/permissions/approval_policy/never.md |
| `permissions.approval_policy_unless_trusted_instructions_file` | `permissions/approval_policy_unless_trusted.md` | codex-rs/prompts/templates/permissions/approval_policy/unless_trusted.md |
| `permissions.approval_policy_on_request_instructions_file` | `permissions/approval_policy_on_request.md` | codex-rs/prompts/templates/permissions/approval_policy/on_request.md |
| `permissions.approval_policy_on_request_auto_review_instructions_file` | `permissions/approval_policy_on_request_auto_review.md` | Operator-authored placeholder |
| `permissions.sandbox_mode_danger_full_access_instructions_file` | `permissions/sandbox_mode_danger_full_access.md` | codex-rs/prompts/templates/permissions/sandbox_mode/danger_full_access.md |
| `permissions.sandbox_mode_workspace_write_instructions_file` | `permissions/sandbox_mode_workspace_write.md` | codex-rs/prompts/templates/permissions/sandbox_mode/workspace_write.md |
| `permissions.sandbox_mode_read_only_instructions_file` | `permissions/sandbox_mode_read_only.md` | codex-rs/prompts/templates/permissions/sandbox_mode/read_only.md |
| `permissions.granular_intro_instructions_file` | `permissions/granular_intro.md` | codex-rs/prompts/src/permissions_instructions.rs :: GRANULAR_INTRO |
| `permissions.granular_prompted_categories_instructions_file` | `permissions/granular_prompted_categories.md` | codex-rs/prompts/src/permissions_instructions.rs :: GRANULAR_PROMPTED_CATEGORIES |
| `permissions.granular_rejected_categories_instructions_file` | `permissions/granular_rejected_categories.md` | codex-rs/prompts/src/permissions_instructions.rs :: GRANULAR_REJECTED_CATEGORIES |
| `permissions.request_permissions_tool_instructions_file` | `permissions/request_permissions_tool.md` | codex-rs/prompts/src/permissions_instructions.rs :: REQUEST_PERMISSIONS_TOOL |
| `permissions.auto_review_approval_suffix_instructions_file` | `permissions/auto_review_approval_suffix.md` | codex-rs/prompts/src/permissions_instructions.rs :: AUTO_REVIEW_SUFFIX |
| `permissions.approved_prefixes_intro_instructions_file` | `permissions/approved_prefixes_intro.md` | codex-rs/prompts/src/permissions_instructions.rs :: APPROVED_PREFIXES |
| `permissions.approval_policy_on_request_rule_request_permission_instructions_file` | `permissions/approval_policy_on_request_rule_request_permission.md` | codex-rs/prompts/templates/permissions/approval_policy/on_request_rule_request_permission.md |
| `agents.root_instructions_file` | `agents/root.md` | codex-rs/prompts/src/model_messages/multi_agent.rs :: DEFAULT_MULTI_AGENT_V2_ROOT_AGENT_USAGE_HINT_TEXT |
| `agents.subagent_instructions_file` | `agents/subagent.md` | codex-rs/prompts/src/model_messages/multi_agent.rs :: DEFAULT_MULTI_AGENT_V2_SUBAGENT_USAGE_HINT_TEXT |
| `agents.explicit_instructions_file` | `agents/explicit.md` | codex-rs/prompts/src/model_messages/multi_agent.rs :: EXPLICIT_REQUEST_ONLY_MULTI_AGENT_MODE_TEXT |
| `agents.proactive_instructions_file` | `agents/proactive.md` | codex-rs/prompts/src/model_messages/multi_agent.rs :: PROACTIVE_MULTI_AGENT_MODE_TEXT |
| `agents.hint_instructions_file` | `agents/hint.md` | Operator-authored placeholder |
| `agents.hierarchical_instructions_file` | `agents/hierarchical.md` | codex-rs/prompts/src/model_messages/multi_agent.rs :: DEFAULT_MULTI_AGENT_V2_ROOT_AGENT_USAGE_HINT_TEXT |
| `agents.spawn_agent_tool_instructions_file` | `agents/spawn_agent_tool.md` | Operator-authored placeholder |
| `agents.send_message_tool_instructions_file` | `agents/send_message_tool.md` | Operator-authored placeholder |
| `agents.followup_task_tool_instructions_file` | `agents/followup_task_tool.md` | Operator-authored placeholder |
| `agents.wait_agent_tool_instructions_file` | `agents/wait_agent_tool.md` | Operator-authored placeholder |
| `agents.interrupt_agent_tool_instructions_file` | `agents/interrupt_agent_tool.md` | Operator-authored placeholder |
| `agents.list_agents_tool_instructions_file` | `agents/list_agents_tool.md` | Operator-authored placeholder |
| `agents.create_channel_tool_instructions_file` | `agents/create_channel_tool.md` | Operator-authored placeholder |
| `agents.get_channels_tool_instructions_file` | `agents/get_channels_tool.md` | Operator-authored placeholder |
| `agents.list_threads_tool_instructions_file` | `agents/list_threads_tool.md` | Operator-authored placeholder |
| `agents.search_posts_tool_instructions_file` | `agents/search_posts_tool.md` | Operator-authored placeholder |
| `agents.read_thread_tool_instructions_file` | `agents/read_thread_tool.md` | Operator-authored placeholder |
| `agents.read_post_tool_instructions_file` | `agents/read_post_tool.md` | Operator-authored placeholder |
| `agents.subscribe_tool_instructions_file` | `agents/subscribe_tool.md` | Operator-authored placeholder |
| `agents.unsubscribe_tool_instructions_file` | `agents/unsubscribe_tool.md` | Operator-authored placeholder |
| `agents.post_tool_instructions_file` | `agents/post_tool.md` | Operator-authored placeholder |
| `guardian.policy_instructions_file` | `guardian/policy.md` | codex-rs/prompts/templates/guardian/policy.md |
| `guardian.policy_template_instructions_file` | `guardian/policy_template.md` | codex-rs/prompts/templates/guardian/policy_template.md |
| `guardian.node_repl_policy_instructions_file` | `guardian/node_repl_policy.md` | codex-rs/prompts/templates/guardian/node_repl_policy.md |
| `guardian.rejection_instructions_file` | `guardian/rejection.md` | codex-rs/prompts/src/model_messages/guardian.rs :: REJECTION_INSTRUCTIONS |
| `guardian.timeout_instructions_file` | `guardian/timeout.md` | codex-rs/prompts/src/model_messages/guardian.rs :: TIMEOUT_INSTRUCTIONS |
| `guardian.classifier_instructions_file` | `guardian/classifier.md` | codex-rs/prompts/templates/guardian/classifier_instructions.md |
| `tools.request_user_input_async_instructions_file` | `tools/request_user_input_async.md` | codex-rs/prompts/src/model_messages.rs :: REQUEST_USER_INPUT_ASYNC_DESCRIPTION |
| `tools.code_mode_exec_instructions_file` | `tools/code_mode_exec.md` | Operator-authored placeholder |
| `tools.code_mode_wait_instructions_file` | `tools/code_mode_wait.md` | Operator-authored placeholder |
| `tools.code_mode_deferred_instructions_file` | `tools/code_mode_deferred.md` | Operator-authored placeholder |
| `tools.list_mcp_resources_instructions_file` | `tools/list_mcp_resources.md` | Operator-authored placeholder |
| `tools.list_mcp_resource_templates_instructions_file` | `tools/list_mcp_resource_templates.md` | Operator-authored placeholder |
| `tools.read_mcp_resource_instructions_file` | `tools/read_mcp_resource.md` | Operator-authored placeholder |
| `tools.request_user_input_instructions_file` | `tools/request_user_input.md` | Operator-authored placeholder |
| `tools.search_instructions_file` | `tools/search.md` | codex-rs/core/templates/search_tool/tool_description.md |
| `confirmation.browser_use_instructions_file` | `confirmation/browser_use.md` | Operator-authored placeholder |
| `confirmation.computer_use_instructions_file` | `confirmation/computer_use.md` | Operator-authored placeholder |
| `token_budget.reminder_instructions_file` | `token_budget/reminder.md` | codex-rs/prompts/src/model_messages.rs :: REMINDER_MESSAGE_TEMPLATE |
| `token_budget.guidance_instructions_file` | `token_budget/guidance.md` | Operator-authored placeholder |
| `token_budget.auto_compact_fallback_instructions_file` | `token_budget/auto_compact_fallback.md` | Operator-authored placeholder |
| `realtime.start_instructions_file` | `realtime/start.md` | codex-rs/prompts/templates/realtime/realtime_start.md |
| `realtime.backend_instructions_file` | `realtime/backend.md` | codex-rs/prompts/templates/realtime/backend_prompt.md |
| `realtime.startup_context_instructions_file` | `realtime/startup_context.md` | Operator-authored placeholder |
| `review.rubric_instructions_file` | `review/rubric.md` | codex-rs/prompts/templates/review/rubric.md |
| `review.uncommitted_instructions_file` | `review/uncommitted.md` | codex-rs/prompts/src/review_request.rs :: UNCOMMITTED_PROMPT |
| `review.base_branch_instructions_file` | `review/base_branch.md` | codex-rs/prompts/src/review_request.rs :: BASE_BRANCH_PROMPT |
| `review.base_branch_backup_instructions_file` | `review/base_branch_backup.md` | codex-rs/prompts/src/review_request.rs :: BASE_BRANCH_PROMPT_BACKUP |
| `review.commit_instructions_file` | `review/commit.md` | codex-rs/prompts/src/review_request.rs :: COMMIT_PROMPT |
| `review.commit_with_title_instructions_file` | `review/commit_with_title.md` | codex-rs/prompts/src/review_request.rs :: COMMIT_PROMPT_WITH_TITLE |
| `tui.init_instructions_file` | `tui/init.md` | codex-rs/tui/assets/prompt_for_init_command.md |
| `memory.stage_one_system_instructions_file` | `memory/stage_one_system.md` | codex-rs/memories/write/templates/memories/stage_one_system.md |
| `memory.stage_one_system_v2_instructions_file` | `memory/stage_one_system_v2.md` | codex-rs/memories/write/templates/memories/stage_one_system_v2.md |
| `memory.consolidation_instructions_file` | `memory/consolidation.md` | codex-rs/memories/write/templates/memories/consolidation.md |
| `memory.consolidation_v2_instructions_file` | `memory/consolidation_v2.md` | codex-rs/memories/write/templates/memories/consolidation_v2.md |
| `memory.read_path_instructions_file` | `memory/read_path.md` | codex-rs/ext/memories/templates/memories/read_path.md |
| `memory.read_path_v2_instructions_file` | `memory/read_path_v2.md` | codex-rs/ext/memories/templates/memories/read_path_v2.md |
| `goals.continuation_instructions_file` | `goals/continuation.md` | codex-rs/ext/goal/templates/goals/continuation.md |
| `goals.budget_limit_instructions_file` | `goals/budget_limit.md` | codex-rs/ext/goal/templates/goals/budget_limit.md |
| `goals.objective_updated_instructions_file` | `goals/objective_updated.md` | codex-rs/ext/goal/templates/goals/objective_updated.md |

The additional dynamic map `[instruction_overrides.tools.descriptions]` accepts
quoted fully qualified names, for example `"functions.exec_command" = "/absolute/path.md"`.
The runtime tool name, not a UI display label, is the lookup key. Names must contain
exactly namespace + tool components (ASCII letters/digits/underscore/hyphen).

Retired keys (rejected rather than silently ignored):

* `permissions.approval_policy_on_failure_instructions_file`: The current upstream approval enum no longer has OnFailure.
* `review.exit_success_instructions_file`: History/status text is intentionally not overridable.
* `review.exit_interrupted_instructions_file`: History/status text is intentionally not overridable.
