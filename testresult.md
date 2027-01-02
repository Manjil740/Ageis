# Forge test results

Local acceptance and regression dashboard. The graph and detailed results refresh after each run of the report command. Historical counts come from completed test runs recorded in `TODO.md` and the development session.

```bash
.venv/bin/python tests/update_test_report.py
```

This report stays on the development device alongside the private test suite. It contains test outcomes and timing, with no raw microphone audio, conversation transcripts or credentials.

<!-- RESULTS-START -->
**Latest run:** 2027-01-01T22:08:38+05:45

**Outcome:** PASS · 545 cases · 36.29s

| Passed | Failed | Errors | Skipped |
|---:|---:|---:|---:|
| 545 | 0 | 0 | 0 |

## Regression progression

```mermaid
xychart-beta
    title "Forge automated regression tests passed"
    x-axis ["Phase 11", "Conversation", "Voice tuning", "Windows review", "Direct actions", "Voice part one", "Run 1", "Run 2", "Run 3", "Run 4", "Run 5"]
    y-axis "Passed tests" 0 --> 600
    line [472, 481, 484, 493, 505, 520, 532, 536, 543, 545, 545]
```

| Milestone | Passed | Recorded time |
|---|---:|---|
| Phase 11 | 472 | Historical acceptance record |
| Conversation | 481 | Historical acceptance record |
| Voice tuning | 484 | Historical acceptance record |
| Windows review | 493 | Historical acceptance record |
| Direct actions | 505 | Historical acceptance record |
| Voice part one | 520 | Historical acceptance record |
| Run 1 | 532 | 2027-01-01T14:16:38+05:45 |
| Run 2 | 536 | 2027-01-01T16:40:09+05:45 |
| Run 3 | 543 | 2027-01-01T22:02:23+05:45 |
| Run 4 | 545 | 2027-01-01T22:07:28+05:45 |
| Run 5 | 545 | 2027-01-01T22:08:38+05:45 |

## Test modules

| Module | Pass | Fail | Error | Skip |
|---|---:|---:|---:|---:|
| `tests.test_app_acquisition_and_launcher` | 12 | 0 | 0 | 0 |
| `tests.test_background_release` | 9 | 0 | 0 | 0 |
| `tests.test_cli` | 7 | 0 | 0 | 0 |
| `tests.test_config` | 27 | 0 | 0 | 0 |
| `tests.test_control` | 6 | 0 | 0 | 0 |
| `tests.test_conversation_experience` | 12 | 0 | 0 | 0 |
| `tests.test_conversation_logging` | 4 | 0 | 0 | 0 |
| `tests.test_decomposer` | 28 | 0 | 0 | 0 |
| `tests.test_desktop` | 12 | 0 | 0 | 0 |
| `tests.test_doctor` | 14 | 0 | 0 | 0 |
| `tests.test_events` | 2 | 0 | 0 | 0 |
| `tests.test_executor` | 17 | 0 | 0 | 0 |
| `tests.test_installation` | 6 | 0 | 0 | 0 |
| `tests.test_ipc` | 5 | 0 | 0 | 0 |
| `tests.test_languages` | 30 | 0 | 0 | 0 |
| `tests.test_llm` | 37 | 0 | 0 | 0 |
| `tests.test_logged_command_recovery` | 9 | 0 | 0 | 0 |
| `tests.test_memory` | 22 | 0 | 0 | 0 |
| `tests.test_overlay` | 2 | 0 | 0 | 0 |
| `tests.test_parallel` | 6 | 0 | 0 | 0 |
| `tests.test_phase11_experience` | 15 | 0 | 0 | 0 |
| `tests.test_phase8_voice_privilege` | 3 | 0 | 0 | 0 |
| `tests.test_plan_store` | 8 | 0 | 0 | 0 |
| `tests.test_project_strategies` | 10 | 0 | 0 | 0 |
| `tests.test_recognition_foundation` | 15 | 0 | 0 | 0 |
| `tests.test_release_acceptance` | 1 | 0 | 0 | 0 |
| `tests.test_research` | 7 | 0 | 0 | 0 |
| `tests.test_resume` | 9 | 0 | 0 | 0 |
| `tests.test_schema` | 48 | 0 | 0 | 0 |
| `tests.test_setup` | 4 | 0 | 0 | 0 |
| `tests.test_shield` | 59 | 0 | 0 | 0 |
| `tests.test_storage` | 13 | 0 | 0 | 0 |
| `tests.test_templates` | 13 | 0 | 0 | 0 |
| `tests.test_tools` | 33 | 0 | 0 | 0 |
| `tests.test_voice` | 9 | 0 | 0 | 0 |
| `tests.test_voice_extras` | 3 | 0 | 0 | 0 |
| `tests.test_web` | 7 | 0 | 0 | 0 |
| `tests.test_windows_compatibility` | 9 | 0 | 0 | 0 |
| `tests.test_windows_executable_and_actions` | 12 | 0 | 0 | 0 |

## Individual test cases

Expand any module to inspect every recorded case and its result.

<details>
<summary>tests.test_app_acquisition_and_launcher — 12 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_explicit_app_acquisition_routes_before_the_model[Install Roblox] | PASS | 0.010 |
| test_explicit_app_acquisition_routes_before_the_model[Can you please install Roblox for me?] | PASS | 0.003 |
| test_explicit_app_acquisition_routes_before_the_model[I want you to install Roblox on my computer] | PASS | 0.002 |
| test_explicit_app_acquisition_routes_before_the_model[Forge, can you download and install Roblox?] | PASS | 0.001 |
| test_explicit_app_acquisition_routes_before_the_model[I'd like you to download Roblox please] | PASS | 0.001 |
| test_explicit_app_acquisition_routes_before_the_model[Could you help me install Roblox on my system?] | PASS | 0.001 |
| test_explicit_app_acquisition_routes_before_the_model[Install Roblox or suggest an alternative] | PASS | 0.001 |
| test_project_requests_and_app_name_filler_remain_distinct | PASS | 0.001 |
| test_related_catalog_web_result_requires_download_permission | PASS | 0.000 |
| test_missing_catalog_web_evidence_is_reported_without_unverified_download | PASS | 0.001 |
| test_launcher_waits_for_delayed_visual_evidence | PASS | 0.000 |
| test_launcher_wait_does_not_continue_after_user_moves_pointer | PASS | 0.001 |

</details>

<details>
<summary>tests.test_background_release — 9 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_custom_wake_requires_exact_prefix_and_preserves_command | PASS | 0.001 |
| test_idle_capture_does_not_cut_off_late_wake | PASS | 0.002 |
| test_recheck_uncertain_english_and_suppress_repetition | PASS | 0.003 |
| test_package_download_requires_two_approvals_and_never_deploys | PASS | 0.001 |
| test_package_search_denial_and_untrusted_origin | PASS | 0.000 |
| test_settings_can_edit_and_forget_facts | PASS | 4.116 |
| test_managed_desktop_install_creates_console_free_startup | PASS | 0.125 |
| test_done_and_shutdown_keep_applications_open | PASS | 0.005 |
| test_brave_recognition_suggests_installed_name | PASS | 0.002 |

</details>

<details>
<summary>tests.test_cli — 7 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_new_plan_only_run_show_and_list | PASS | 0.129 |
| test_new_defaults_to_fresh_workspace_and_runs | PASS | 0.118 |
| test_pause_resume_and_abort_inactive_plans | PASS | 0.154 |
| test_cli_failure_report_and_exit_code | PASS | 0.099 |
| test_registered_plan_lifecycle_tools | PASS | 0.116 |
| test_recursive_plan_execution_blocked_before_prompt | PASS | 0.001 |
| test_plan_run_and_abort_tools | PASS | 0.113 |

</details>

<details>
<summary>tests.test_config — 27 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_default_configuration | PASS | 0.001 |
| test_configuration_precedence | PASS | 0.009 |
| test_settings_can_implement_data_dir_override | PASS | 0.007 |
| test_dotenv_literal_paths_and_comments | PASS | 0.000 |
| test_dotenv_invalid_assignment | PASS | 0.001 |
| test_invalid_environment_values[FORGE_MAX_STEPS-0] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_MAX_REPLANS--1] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_MAX_TOOL_CALLS-two] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_MAX_WALL_SECONDS-0] | PASS | 0.003 |
| test_invalid_environment_values[FORGE_STEP_TIMEOUT--5] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_RESULT_CHARS-0] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_AUTO_APPROVE_LOW-maybe] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_IPC_PORT-65536] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_LLM_PROVIDER-unknown] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_LLM_URL-file:///data] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_LLM_URL-http://localhost:invalid] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_MODEL_PLAN- ] | PASS | 0.001 |
| test_invalid_environment_values[FORGE_DATA_DIR-] | PASS | 0.000 |
| test_invalid_settings[value0] | PASS | 0.006 |
| test_invalid_settings[value1] | PASS | 0.007 |
| test_invalid_settings[value2] | PASS | 0.005 |
| test_invalid_settings[value3] | PASS | 0.009 |
| test_invalid_settings[value4] | PASS | 0.007 |
| test_corrupt_settings_are_not_overwritten | PASS | 0.002 |
| test_data_initialization_preserves_existing_files | PASS | 0.024 |
| test_initialization_rejects_wrong_store_shape | PASS | 0.017 |
| test_external_provider_has_separate_embedding_url | PASS | 0.001 |

</details>

<details>
<summary>tests.test_control — 6 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_control_state_atomic_revisions_and_abort_is_terminal | PASS | 0.029 |
| test_external_pause_resume_during_running_command | PASS | 2.850 |
| test_external_abort_terminates_running_command | PASS | 0.582 |
| test_pause_during_retry_delay_and_resume | PASS | 1.782 |
| test_paused_runner_can_be_restarted_after_process_death | PASS | 1.653 |
| test_external_pause_while_waiting_for_consent | PASS | 0.642 |

</details>

<details>
<summary>tests.test_conversation_experience — 12 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_conversation_settings_and_explicit_project | PASS | 0.007 |
| test_strict_permission_reply[Yes.-True] | PASS | 0.001 |
| test_strict_permission_reply[No!-False] | PASS | 0.000 |
| test_strict_permission_reply[Yesterday-None] | PASS | 0.001 |
| test_strict_permission_reply[Yes, but no-None] | PASS | 0.000 |
| test_strict_permission_reply[Don't approve-None] | PASS | 0.000 |
| test_voice_wake_followup_and_goodbye_without_review | PASS | 0.003 |
| test_vocal_approval_bound_to_pending_action[Yes-True] | PASS | 0.361 |
| test_vocal_approval_bound_to_pending_action[No-False] | PASS | 0.364 |
| test_settings_hold_is_limited_to_audio_tests | PASS | 0.004 |
| test_self_knowledge_uses_actual_configuration | PASS | 0.003 |
| test_speech_pauses_are_compacted_without_removing_voice | PASS | 0.001 |

</details>

<details>
<summary>tests.test_conversation_logging — 4 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_log_is_opt_in_persistent_and_credential_redacted | PASS | 0.002 |
| test_bounded_conversation_rotation_preserves_json_records | PASS | 0.002 |
| test_background_logs_transcripts_replies_and_decisions | PASS | 0.820 |
| test_logging_control_is_deterministic_and_durable | PASS | 0.003 |

</details>

<details>
<summary>tests.test_decomposer — 28 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_exact_literal_file_goal_uses_verified_plan_without_model | PASS | 0.002 |
| test_scripted_goal_produces_valid_persisted_dag | PASS | 0.018 |
| test_generation_only_does_not_persist_plan | PASS | 0.007 |
| test_ollama_adapter_to_persisted_plan | PASS | 0.013 |
| test_compact_model_can_return_short_ordered_project_steps | PASS | 0.009 |
| test_decomposition_retries_json_then_dag_error | PASS | 0.014 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[None] | PASS | 0.008 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft1] | PASS | 0.011 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft2] | PASS | 0.009 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft3] | PASS | 0.010 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft4] | PASS | 0.009 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft5] | PASS | 0.010 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft6] | PASS | 0.009 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft7] | PASS | 0.009 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft8] | PASS | 0.008 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft9] | PASS | 0.009 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft10] | PASS | 0.008 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft11] | PASS | 0.009 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft12] | PASS | 0.009 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft13] | PASS | 0.008 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft14] | PASS | 0.007 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft15] | PASS | 0.008 |
| test_malformed_plans_exhaust_bounded_retries_without_persistence[draft16] | PASS | 0.008 |
| test_host_controls_identity_workspace_and_runtime_state | PASS | 0.010 |
| test_provider_connection_error_propagates_without_repair | PASS | 0.010 |
| test_prompt_includes_context_and_bounds_memory_facts | PASS | 0.012 |
| test_workspace_snapshot_limits_and_determinism | PASS | 0.005 |
| test_workspace_snapshot_does_not_follow_external_links | PASS | 0.001 |

</details>

<details>
<summary>tests.test_desktop — 12 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_visible_firefox_search_click_and_verify | PASS | 0.000 |
| test_missing_browser_offers_installed_alternatives_and_waits | PASS | 0.000 |
| test_ambiguous_result_never_clicks | PASS | 0.000 |
| test_precise_app_command_routing | PASS | 0.000 |
| test_close_commands_are_distinct_from_open_and_compound_requests | PASS | 0.001 |
| test_simple_calculation_works_without_local_llm | PASS | 0.000 |
| test_work_cleanup_only_closes_exact_new_windows | PASS | 0.002 |
| test_visible_launch_supports_non_browser_and_registered_alias | PASS | 0.001 |
| test_distinguishes_search_query_from_full_registered_label | PASS | 0.000 |
| test_popup_regions_exclude_unrelated_taskbar_changes | PASS | 0.050 |
| test_cinnamon_uses_category_geometry_to_exclude_favorites_and_search | PASS | 0.002 |
| test_voice_suggestion_uses_exact_installed_alias_and_needs_confirmation | PASS | 0.001 |

</details>

<details>
<summary>tests.test_doctor — 14 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_fetch_json_reads_provider_response | PASS | 0.000 |
| test_fetch_json_rejects_invalid_responses[[]] | PASS | 0.000 |
| test_fetch_json_rejects_invalid_responses[not JSON] | PASS | 0.001 |
| test_fetch_json_reports_http_error | PASS | 0.001 |
| test_doctor_healthy_provider | PASS | 0.022 |
| test_doctor_missing_model | PASS | 0.017 |
| test_doctor_connection_error | PASS | 0.018 |
| test_doctor_malformed_provider_response | PASS | 0.029 |
| test_doctor_separate_embedding_provider | PASS | 0.020 |
| test_doctor_invalid_data_dir | PASS | 0.005 |
| test_plain_output | PASS | 0.002 |
| test_cli_returns_failing_status | PASS | 0.004 |
| test_cli_returns_success | PASS | 0.005 |
| test_cli_reports_config_errors | PASS | 0.006 |

</details>

<details>
<summary>tests.test_events — 2 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_publish_named_and_wildcard_events | PASS | 0.000 |
| test_subscriber_failure_does_not_break_other_subscribers | PASS | 0.001 |

</details>

<details>
<summary>tests.test_executor — 17 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_multi_step_project_think_defer_templates_and_test_execution | PASS | 0.393 |
| test_direct_and_tool_verifiers | PASS | 0.004 |
| test_verification_failure_retries_with_exponential_backoff | PASS | 0.218 |
| test_replan_retry_resets_attempts | PASS | 0.190 |
| test_replan_insert_repairs_prerequisites_and_preserves_done_work | PASS | 0.333 |
| test_replan_abort_skips_downstream_and_independent_pending_work | PASS | 0.102 |
| test_replan_budget_is_resumable_after_raising_limit | PASS | 0.214 |
| test_oversized_replan_is_checkpointed_and_applied_after_budget_raise | PASS | 0.218 |
| test_tool_call_budget_counts_verifier_and_resumes_without_primary_replay | PASS | 0.131 |
| test_step_budget_can_be_raised_and_resumed | PASS | 0.138 |
| test_wall_budget_is_persistent_and_output_is_checkpointed | PASS | 0.092 |
| test_full_output_log_and_bounded_plan_result | PASS | 0.076 |
| test_primary_consent_denial_then_explicit_resume | PASS | 0.135 |
| test_failure_after_consent_resume_uses_normal_retry | PASS | 0.166 |
| test_verifier_consent_denial_resumes_without_duplicate_main_effect | PASS | 0.161 |
| test_control_hook_pauses_and_resumes | PASS | 0.091 |
| test_fake_host_in_memory_files_and_tool_verification | PASS | 0.103 |

</details>

<details>
<summary>tests.test_installation — 6 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_settings_apply_over_env_preserve_secrets_and_validate | PASS | 0.015 |
| test_install_remove_keep_and_reinstall_then_delete | PASS | 0.174 |
| test_install_refuses_unmanaged_directory | PASS | 0.003 |
| test_attach_data_refuses_unmanaged_personal_directory | PASS | 0.003 |
| test_settings_audio_test_is_explicit_and_bounded | PASS | 0.002 |
| test_release_wizard_focuses_on_english | PASS | 0.001 |

</details>

<details>
<summary>tests.test_ipc — 5 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_ipc_authentication_and_plan_commands | PASS | 0.111 |
| test_ipc_high_risk_requires_authenticated_nonce_even_with_yes | PASS | 0.190 |
| test_ipc_application_launch_uses_visible_path_with_consent | PASS | 0.001 |
| test_ipc_rejects_empty_token_before_opening_socket | PASS | 0.001 |
| test_json_lines_fragmented_messages_and_invalid_input | PASS | 0.002 |

</details>

<details>
<summary>tests.test_languages — 30 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_local_app_intents[\u092b\u093e\u092f\u0930\u092b\u0915\u094d\u0938 \u0916\u094b\u0932\u094d\u0928\u0941\u0939\u094b\u0938\u094d\u0964-Firefox] | PASS | 0.002 |
| test_local_app_intents[Firefox \u0916\u094b\u0932\u094d\u0926\u0947\u090a-Firefox] | PASS | 0.001 |
| test_local_app_intents[\u092b\u093e\u092f\u0930 \u092b\u0915\u094d\u0938 \u0916\u094b\u0932-Firefox] | PASS | 0.000 |
| test_local_app_intents[Firefox\u0932\u093e\u0908 \u0916\u094b\u0932-Firefox] | PASS | 0.000 |
| test_local_app_intents[\u092c\u094d\u0930\u093e\u0909\u091c\u0930 \u0916\u094b\u0932 \u0928-Browser] | PASS | 0.000 |
| test_local_app_intents[File Manager \u0916\u094b\u0932\u094d\u0928\u0941\u0939\u094b\u0938-File Manager] | PASS | 0.001 |
| test_local_app_intents[\u091f\u0940 \u0932\u0928\u094d\u091a\u0930 \u0916\u094b\u0932\u094d\u0928\u0941\u0939\u094b\u0938\u094d-TLauncher] | PASS | 0.000 |
| test_local_app_intents[TLauncher open gara-TLauncher] | PASS | 0.000 |
| test_local_app_intents[\u092b\u093e\u0907\u0932 \u092e\u094d\u092f\u093e\u0928\u0947\u091c\u0930 \u0916\u094b\u0932-File Manager] | PASS | 0.000 |
| test_local_app_intents[\u092b\u093c\u093e\u092f\u0930\u092b\u093c\u0949\u0915\u094d\u0938 \u0916\u094b\u0932\u093f\u090f-Firefox] | PASS | 0.000 |
| test_local_app_intents[\u6253\u5f00\u706b\u72d0\u3002-Firefox] | PASS | 0.000 |
| test_local_app_intents[abre Firefox-Firefox] | PASS | 0.000 |
| test_local_app_intents[ouvre Firefox-Firefox] | PASS | 0.000 |
| test_local_app_intents[apri Firefox-Firefox] | PASS | 0.000 |
| test_compound_commands_not_dispatched_as_apps[\u092b\u093e\u092f\u0930\u092b\u0915\u094d\u0938 \u0916\u094b\u0932 \u0905\u0928\u093f \u0921\u093e\u0909\u0928\u0932\u094b\u0921 \u0917\u0930] | PASS | 0.000 |
| test_compound_commands_not_dispatched_as_apps[\u6253\u5f00\u706b\u72d0\u7136\u540e\u4e0b\u8f7d] | PASS | 0.000 |
| test_compound_commands_not_dispatched_as_apps[abre Firefox y despu\xe9s descarga] | PASS | 0.000 |
| test_compound_commands_not_dispatched_as_apps[Open Firefox and download a file] | PASS | 0.000 |
| test_supported_language_choices_and_preferred_recognition | PASS | 0.006 |
| test_localized_desktop_result_preserves_application_identity | PASS | 0.001 |
| test_native_corrections_are_distinct_from_actual_intents | PASS | 0.001 |
| test_nepali_recheck_keeps_both_transcriptions[ne-\u0906\u0935\u0947\u0926\u0928 \u092b\u093e\u0930\u0915\u094b \u0909\u0938\u0915\u094b-\u0916\u094b\u0932\u094d\u0928\u0941\u0939\u094b\u0938\u094d, Firefox \u0916\u094b\u0932\u094d\u0921,] | PASS | 0.001 |
| test_nepali_recheck_keeps_both_transcriptions[auto-\u0916\u094b\u0932\u094d\u0928\u0941\u0939\u094b\u0938\u094d, Firefox \u0916\u094b\u0932\u094d\u0921,-\u0906\u0935\u0947\u0926\u0928 \u092b\u093e\u0930\u0915\u094b \u0909\u0938\u0915\u094b] | PASS | 0.001 |
| test_voice_language_models_and_overlay_messages | PASS | 0.001 |
| test_language_matched_kokoro_voice[en-af_heart-en-us] | PASS | 0.001 |
| test_language_matched_kokoro_voice[hi-hf_alpha-hi] | PASS | 0.001 |
| test_language_matched_kokoro_voice[zh-zf_xiaobei-cmn] | PASS | 0.001 |
| test_language_matched_kokoro_voice[es-ef_dora-es] | PASS | 0.001 |
| test_language_matched_kokoro_voice[fr-ff_siwis-fr-fr] | PASS | 0.001 |
| test_language_matched_kokoro_voice[it-if_sara-it] | PASS | 0.001 |

</details>

<details>
<summary>tests.test_llm — 37 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_ollama_request_and_json_mode | PASS | 0.000 |
| test_ollama_non_json_completion | PASS | 0.000 |
| test_ollama_connection_error_has_exact_recovery[error0] | PASS | 0.000 |
| test_ollama_connection_error_has_exact_recovery[error1] | PASS | 0.000 |
| test_ollama_missing_model | PASS | 0.000 |
| test_ollama_invalid_response[reply0] | PASS | 0.000 |
| test_ollama_invalid_response[reply1] | PASS | 0.000 |
| test_ollama_invalid_response[reply2] | PASS | 0.000 |
| test_ollama_invalid_response[reply3] | PASS | 0.000 |
| test_openai_compatible_request[] | PASS | 0.000 |
| test_openai_compatible_request[test-key] | PASS | 0.000 |
| test_openai_compatible_auth_failure | PASS | 0.000 |
| test_openai_invalid_completion | PASS | 0.000 |
| test_router_selects_model_per_task | PASS | 0.001 |
| test_router_reuses_equal_models | PASS | 0.000 |
| test_router_applies_lightweight_ollama_runtime_limits | PASS | 0.000 |
| test_router_builds_optional_compatible_provider | PASS | 0.000 |
| test_json_extraction[{"x": 1}-expected0] | PASS | 0.000 |
| test_json_extraction[ \ufeff {"x": [true, null]} -expected1] | PASS | 0.000 |
| test_json_extraction[Here is the result:\n{"x": "braces } and [ in string"}\nDone.-expected2] | PASS | 0.000 |
| test_json_extraction[Here you go:\n```json\n{"x": 1}\n```\n-expected3] | PASS | 0.000 |
| test_json_extraction[Output: [1, {"x": 2}]-expected4] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[no JSON] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[{"x": {"valid": 1}] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[{"x":1,"x":2}] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[{"x":NaN}] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[{"x":1e999}] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[{"x":1}}] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[{"x":1} {"y":2}] | PASS | 0.001 |
| test_json_rejects_malformed_or_ambiguous_output[First {"x":1}. Second {"y":2}.] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[```json\n{"x":1}\n```\n```json\n{"y":2}\n```] | PASS | 0.000 |
| test_json_rejects_malformed_or_ambiguous_output[```json\n{"x":1}\n```\n{"y":2}] | PASS | 0.000 |
| test_json_repair_then_final_retry | PASS | 0.000 |
| test_schema_validation_uses_same_three_attempt_budget | PASS | 0.000 |
| test_json_attempts_exhausted | PASS | 0.000 |
| test_connection_errors_are_not_json_retried | PASS | 0.001 |

</details>

<details>
<summary>tests.test_logged_command_recovery — 9 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_commands_from_conversation_log_route_without_a_model | PASS | 0.002 |
| test_named_application_search_is_not_misrouted_to_web | PASS | 0.000 |
| test_why_after_failed_action_stays_grounded | PASS | 0.001 |
| test_conversation_model_404_falls_back_to_configured_fast_model | PASS | 0.006 |
| test_sign_in_waits_for_starting_ollama_service | PASS | 0.253 |
| test_registered_launcher_fallback_does_not_bypass_user_stop | PASS | 0.003 |
| test_registered_launcher_requires_verified_command_echo[gtk-launch firefox-True] | PASS | 0.003 |
| test_registered_launcher_requires_verified_command_echo[gtk-launch unrelated-False] | PASS | 0.002 |
| test_spotify_search_verifies_visible_top_bar_and_never_plays | PASS | 0.001 |

</details>

<details>
<summary>tests.test_memory — 22 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_facts_preserve_legacy_values_and_record_provenance | PASS | 0.027 |
| test_fact_value_types_and_invalid_data | PASS | 0.028 |
| test_concurrent_fact_and_vector_writes_keep_independent_entries | PASS | 0.374 |
| test_embedding_adapter_uses_selected_ollama_model_and_batch | PASS | 0.001 |
| test_invalid_embedding_responses_rejected[body0] | PASS | 0.003 |
| test_invalid_embedding_responses_rejected[body1] | PASS | 0.005 |
| test_invalid_embedding_responses_rejected[body2] | PASS | 0.002 |
| test_invalid_embedding_responses_rejected[body3] | PASS | 0.002 |
| test_invalid_embedding_responses_rejected[body4] | PASS | 0.003 |
| test_invalid_embedding_responses_rejected[body5] | PASS | 0.006 |
| test_embedding_dimension_and_connection_errors_are_readable | PASS | 0.005 |
| test_search_ranks_cosine_persists_vectors_and_reuses_them | PASS | 0.069 |
| test_changed_facts_and_model_dimensions_reindex | PASS | 0.049 |
| test_same_model_dimension_change_reindexes | PASS | 0.036 |
| test_unavailable_embeddings_preserve_facts_and_use_keyword_search | PASS | 0.018 |
| test_empty_memory_never_calls_ollama | PASS | 0.007 |
| test_corrupt_index_is_preserved_and_keyword_fallback_works | PASS | 0.019 |
| test_lazy_indexing_is_bounded_and_prioritizes_keyword_matches | PASS | 0.127 |
| test_memory_tools_require_consent_and_return_provenance | PASS | 0.027 |
| test_completed_plan_is_remembered_and_retrieved_in_next_goal | PASS | 0.136 |
| test_reconcile_backfills_completed_plan_with_missing_summary | PASS | 0.094 |
| test_current_context_overrides_retrieved_memory | PASS | 0.027 |

</details>

<details>
<summary>tests.test_overlay — 2 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_overlay_top_center_subtitle_and_reduced_motion | PASS | 0.020 |
| test_overlay_animates_only_in_active_states | PASS | 0.346 |

</details>

<details>
<summary>tests.test_parallel — 6 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_independent_writes_actually_overlap_and_dependencies_wait | PASS | 0.214 |
| test_conflicting_files_and_default_serial_schedule | PASS | 0.420 |
| test_parallel_preapproval_does_not_run_earlier_actions_after_denial | PASS | 0.267 |
| test_parallel_reserves_tool_budget_without_overshoot | PASS | 0.116 |
| test_parallel_pause_checkpoints_results_before_resuming | PASS | 0.242 |
| test_parallel_abrupt_death_resumes_serially_without_duplicate_appends | PASS | 0.485 |

</details>

<details>
<summary>tests.test_phase11_experience — 15 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_manual_voice_works_with_wake_disabled_without_routine_review | PASS | 0.001 |
| test_settings_hold_blocks_manual_microphone_without_changing_mute | PASS | 0.001 |
| test_typed_request_remains_available_with_muted_microphone | PASS | 0.001 |
| test_project_pause_resume_uses_existing_control_store | PASS | 0.170 |
| test_stop_speaking_aborts_output_without_more_blocks | PASS | 0.001 |
| test_wake_recovers_noisy_greeting_but_still_rejects_unrelated_phrase | PASS | 0.002 |
| test_local_model_unavailable_is_not_an_online_research_request | PASS | 0.011 |
| test_local_ollama_start_is_user_level_and_loopback_only | PASS | 0.001 |
| test_model_preparation_reuses_available_models_and_targets_configured_server | PASS | 0.000 |
| test_local_speech_asset_reuse_copies_only_selected_assets | PASS | 0.035 |
| test_wake_rejects_explicit_longer_word_and_clears_old_alternatives | PASS | 0.002 |
| test_cancelled_native_approval_stops_only_its_dialog | PASS | 0.003 |
| test_duplicate_launcher_signals_existing_control_panel | PASS | 0.004 |
| test_wake_phrase_settings_test_never_dispatches_command | PASS | 0.001 |
| test_venv_bootstrap_can_reuse_checkout_pip_when_system_python_lacks_it | PASS | 0.001 |

</details>

<details>
<summary>tests.test_phase8_voice_privilege — 3 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_streaming_endpoint_trims_silence_and_skips_nonspeech | PASS | 0.001 |
| test_privilege_request_is_exact_user_handoff | PASS | 0.000 |
| test_ai_child_process_cannot_gain_new_privileges | PASS | 0.083 |

</details>

<details>
<summary>tests.test_plan_store — 8 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_plan_create_load_and_checkpoint | PASS | 0.022 |
| test_create_never_overwrites_existing_plan | PASS | 0.009 |
| test_concurrent_create_keeps_exactly_one_plan | PASS | 0.057 |
| test_save_requires_existing_plan | PASS | 0.002 |
| test_list_plans_sorted_and_empty | PASS | 0.013 |
| test_reject_unsafe_plan_id | PASS | 0.001 |
| test_load_rejects_corrupt_and_mismatched_plans | PASS | 0.014 |
| test_create_enforces_step_budget_but_loading_does_not | PASS | 0.010 |

</details>

<details>
<summary>tests.test_project_strategies — 10 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_typed_flask_resource_builds_and_runs_independent_tests | PASS | 1.041 |
| test_resource_strategy_does_not_replace_more_complex_requirements | PASS | 0.000 |
| test_artifact_generation_uses_real_previous_source_and_rejects_added_dependency | PASS | 0.664 |
| test_unittest_zero_tests_does_not_report_success | PASS | 0.073 |
| test_project_tests_import_the_real_implementation | PASS | 0.002 |
| test_calculator_literal_oracles_checked_against_requested_operation | PASS | 0.001 |
| test_arithmetic_api_compiles_independent_tests_without_model_test_source | PASS | 0.678 |
| test_explicit_function_api_compiles_json_test_scenarios | PASS | 0.775 |
| test_function_case_compiler_rejects_paths_outside_fixture | PASS | 0.001 |
| test_json_record_store_compiles_explicit_load_append_contract | PASS | 0.816 |

</details>

<details>
<summary>tests.test_recognition_foundation — 15 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_resampling_matches_existing_signal_processing[48000-16000-1536] | PASS | 0.017 |
| test_resampling_matches_existing_signal_processing[44100-16000-1411] | PASS | 0.001 |
| test_resampling_matches_existing_signal_processing[16000-48000-512] | PASS | 0.001 |
| test_resampling_matches_existing_signal_processing[48000-16000-48000] | PASS | 0.005 |
| test_resampling_matches_existing_signal_processing[16000-16000-512] | PASS | 0.002 |
| test_resampling_matches_existing_signal_processing[48000-16000-1] | PASS | 0.002 |
| test_audio_quality_keeps_quiet_speech_and_prepares_mono | PASS | 0.001 |
| test_unusable_audio_stops_before_decoding[samples0-empty] | PASS | 0.000 |
| test_unusable_audio_stops_before_decoding[samples1-non_finite] | PASS | 0.000 |
| test_unusable_audio_stops_before_decoding[samples2-silence] | PASS | 0.000 |
| test_unusable_audio_stops_before_decoding[samples3-too_short] | PASS | 0.000 |
| test_unusable_audio_stops_before_decoding[samples4-clipping] | PASS | 0.000 |
| test_clipping_is_measured_before_the_resampler_can_mask_it | PASS | 0.000 |
| test_invalid_capture_and_invalid_evidence_are_rejected | PASS | 0.000 |
| test_candidate_assessment_bounded_retry_and_repetition | PASS | 0.000 |

</details>

<details>
<summary>tests.test_release_acceptance — 1 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_generate_interrupt_and_resume_flask_todo_api | PASS | 0.684 |

</details>

<details>
<summary>tests.test_research — 7 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_research_requires_consent_then_checks_and_saves_evidence | PASS | 0.024 |
| test_research_denial_no_network_and_bad_claims_rejected | PASS | 0.002 |
| test_alternate_search_needs_new_permission | PASS | 0.001 |
| test_supplied_pages_have_separate_consent_and_corroborate_date | PASS | 0.019 |
| test_conflicting_date_or_negation_prevents_memory_claim | PASS | 0.001 |
| test_redirect_destination_requires_separate_consent | PASS | 0.012 |
| test_research_rejects_public_hostname_with_private_address | PASS | 0.001 |

</details>

<details>
<summary>tests.test_resume — 9 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_kill_after_append_effect_reconciles_without_duplication | PASS | 0.515 |
| test_kill_before_effect_replays_safe_atomic_append_once | PASS | 0.526 |
| test_kill_after_durable_output_restores_full_command_result | PASS | 0.459 |
| test_ambiguous_command_replay_never_autoapproved | PASS | 0.662 |
| test_direct_verifier_reconciles_interrupted_command_without_fabricating_output | PASS | 0.467 |
| test_changed_file_requires_explicit_approval_for_ambiguous_append_replay | PASS | 0.460 |
| test_kill_during_verifier_preserves_successful_primary_effect | PASS | 0.583 |
| test_interrupted_patch_is_reconciled_without_failed_occurrence_count_retry | PASS | 0.389 |
| test_interrupted_deletion_recovers_from_absence_without_new_high_prompt | PASS | 0.393 |

</details>

<details>
<summary>tests.test_schema — 48 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_exact_plan_and_step_json_contract | PASS | 0.002 |
| test_serialized_plan_is_independent_from_live_data | PASS | 0.001 |
| test_defaults_and_think_step | PASS | 0.001 |
| test_dag_accepts_steps_out_of_dependency_order | PASS | 0.001 |
| test_scheduler_cascade_transitive_failure | PASS | 0.001 |
| test_invalid_graph_and_tools[steps0-Duplicate step ID] | PASS | 0.001 |
| test_invalid_graph_and_tools[steps1-unknown dependency] | PASS | 0.001 |
| test_invalid_graph_and_tools[steps2-cycle] | PASS | 0.001 |
| test_invalid_graph_and_tools[steps3-cycle] | PASS | 0.001 |
| test_invalid_graph_and_tools[steps4-duplicate dependencies] | PASS | 0.002 |
| test_invalid_graph_and_tools[steps5-Unknown tool] | PASS | 0.003 |
| test_invalid_graph_and_tools[steps6-required argument] | PASS | 0.002 |
| test_invalid_graph_and_tools[steps7-think steps cannot] | PASS | 0.001 |
| test_invalid_graph_and_tools[steps8-exit_zero] | PASS | 0.001 |
| test_invalid_graph_and_tools[steps9-Unknown tool] | PASS | 0.001 |
| test_invalid_graph_and_tools[steps10-at least one step] | PASS | 0.001 |
| test_max_steps_budget | PASS | 0.000 |
| test_invalid_step_fields[id-../outside] | PASS | 0.000 |
| test_invalid_step_fields[title-] | PASS | 0.000 |
| test_invalid_step_fields[kind-invalid] | PASS | 0.000 |
| test_invalid_step_fields[args-value3] | PASS | 0.000 |
| test_invalid_step_fields[depends_on-value4] | PASS | 0.000 |
| test_invalid_step_fields[deferred-false] | PASS | 0.001 |
| test_invalid_step_fields[max_attempts-0] | PASS | 0.001 |
| test_invalid_step_fields[attempts-True] | PASS | 0.000 |
| test_invalid_step_fields[status-unknown] | PASS | 0.000 |
| test_invalid_step_fields[risk-critical] | PASS | 0.000 |
| test_invalid_step_fields[started_at--1] | PASS | 0.000 |
| test_invalid_step_fields[finished_at-today] | PASS | 0.000 |
| test_invalid_step_fields[verify-value12] | PASS | 0.000 |
| test_invalid_step_fields[verify-value13] | PASS | 0.000 |
| test_invalid_step_fields[verify-value14] | PASS | 0.000 |
| test_invalid_plan_fields[version-2] | PASS | 0.001 |
| test_invalid_plan_fields[version-True] | PASS | 0.000 |
| test_invalid_plan_fields[workspace-relative] | PASS | 0.000 |
| test_invalid_plan_fields[id-../a] | PASS | 0.001 |
| test_invalid_plan_fields[id-CON] | PASS | 0.000 |
| test_invalid_plan_fields[goal-] | PASS | 0.000 |
| test_invalid_plan_fields[status-unknown] | PASS | 0.000 |
| test_invalid_plan_fields[tool_calls--1] | PASS | 0.000 |
| test_invalid_plan_fields[replans-none] | PASS | 0.000 |
| test_invalid_plan_fields[log-value9] | PASS | 0.000 |
| test_invalid_plan_fields[context-value10] | PASS | 0.003 |
| test_template_and_partial_deferred_argument_validation | PASS | 0.002 |
| test_unknown_deferred_args_still_rejected | PASS | 0.001 |
| test_step_result_template_requires_dependency | PASS | 0.001 |
| test_verification_can_reference_current_step_result | PASS | 0.001 |
| test_new_plan_must_not_have_completed_runtime_steps | PASS | 0.001 |

</details>

<details>
<summary>tests.test_setup — 4 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_lightweight_profile_shares_model | PASS | 0.001 |
| test_existing_configuration_preserved_then_explicit_profile_update | PASS | 0.007 |
| test_setup_never_downloads_without_explicit_flag | PASS | 0.021 |
| test_cloud_profile_only_recommends_local_embeddings | PASS | 0.000 |

</details>

<details>
<summary>tests.test_shield — 59 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_risk_can_only_be_raised | PASS | 0.000 |
| test_medium_approval_is_persisted_per_plan_and_tool | PASS | 0.030 |
| test_yes_never_autoapproves_high_and_can_remember_medium | PASS | 0.015 |
| test_high_approval_never_persists | PASS | 0.003 |
| test_string_risk_cannot_bypass_high_consent | PASS | 0.002 |
| test_denied_medium_is_not_remembered | PASS | 0.011 |
| test_low_autoapproval_config_can_be_disabled | PASS | 0.001 |
| test_corrupt_approval_store_fails_closed | PASS | 0.006 |
| test_invalid_plan_id_cannot_escape_approval_directory | PASS | 0.001 |
| test_console_consent_eof_denies | PASS | 0.001 |
| test_console_escapes_terminal_control_characters | PASS | 0.001 |
| test_reject_parent_traversal_and_invalid_paths[../outside] | PASS | 0.003 |
| test_reject_parent_traversal_and_invalid_paths[sub/../file] | PASS | 0.002 |
| test_reject_parent_traversal_and_invalid_paths[sub\\..\\file] | PASS | 0.001 |
| test_reject_parent_traversal_and_invalid_paths[] | PASS | 0.001 |
| test_reject_parent_traversal_and_invalid_paths[a\x00b] | PASS | 0.001 |
| test_absolute_outside_path_rejected | PASS | 0.004 |
| test_symlink_escape_rejected_before_consent | PASS | 0.003 |
| test_path_is_rechecked_after_human_consent | PASS | 0.015 |
| test_internal_symlink_delete_does_not_remove_target | PASS | 0.004 |
| test_recursive_delete_does_not_follow_external_symlink | PASS | 0.003 |
| test_runtime_state_inside_workspace_is_protected | PASS | 0.026 |
| test_root_and_system_writes_blocked | PASS | 0.001 |
| test_denylisted_commands_are_blocked[command0] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command1] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command2] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command3] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command4] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command5] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command6] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command7] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command8] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[del /f /s /q C:\\] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command10] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command11] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command12] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command13] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command14] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command15] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command16] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[command17] | PASS | 0.000 |
| test_denylisted_commands_are_blocked[:(){:\|:&};:] | PASS | 0.000 |
| test_encoded_powershell_denylist | PASS | 0.000 |
| test_denylist_does_not_block_inert_command_arguments | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command0] | PASS | 0.001 |
| test_administrator_elevation_is_user_only[command1] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command2] | PASS | 0.001 |
| test_administrator_elevation_is_user_only[command3] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command4] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command5] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command6] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command7] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command8] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command9] | PASS | 0.001 |
| test_administrator_elevation_is_user_only[command10] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command11] | PASS | 0.000 |
| test_administrator_elevation_is_user_only[command12] | PASS | 0.000 |
| test_sudo_blocked_before_execution_even_with_general_consent | PASS | 0.001 |
| test_registry_blocks_denylist_before_consent | PASS | 0.001 |

</details>

<details>
<summary>tests.test_storage — 13 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_json_round_trip | PASS | 0.007 |
| test_ensure_json_only_creates_missing_store | PASS | 0.013 |
| test_failed_replace_keeps_old_data | PASS | 0.017 |
| test_invalid_serialization_keeps_old_data | PASS | 0.007 |
| test_corrupt_json[{invalid] | PASS | 0.001 |
| test_corrupt_json[NaN] | PASS | 0.002 |
| test_corrupt_json[Infinity] | PASS | 0.002 |
| test_update_exception_keeps_old_data | PASS | 0.008 |
| test_concurrent_process_updates_do_not_lose_data | PASS | 0.553 |
| test_lock_timeout_and_release_after_process_death | PASS | 0.237 |
| test_migrate_consecutive_versions | PASS | 0.015 |
| test_failed_migration_is_atomic | PASS | 0.006 |
| test_reject_future_schema | PASS | 0.006 |

</details>

<details>
<summary>tests.test_templates — 13 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_recursive_templates_preserve_value_types | PASS | 0.002 |
| test_missing_template_key_raises[{{facts.missing}}] | PASS | 0.001 |
| test_missing_template_key_raises[{{steps.s9.result}}] | PASS | 0.001 |
| test_missing_template_key_raises[{{unknown}}] | PASS | 0.001 |
| test_missing_template_key_raises[{{facts.x.y}}] | PASS | 0.000 |
| test_replacement_text_is_not_rendered_twice | PASS | 0.000 |
| test_trim_result_respects_json_character_cap[1] | PASS | 0.000 |
| test_trim_result_respects_json_character_cap[2] | PASS | 0.000 |
| test_trim_result_respects_json_character_cap[10] | PASS | 0.000 |
| test_trim_result_respects_json_character_cap[32] | PASS | 0.000 |
| test_trim_result_respects_json_character_cap[200] | PASS | 0.000 |
| test_trim_result_respects_json_character_cap[4000] | PASS | 0.000 |
| test_trim_preserves_small_results_and_array_shape | PASS | 0.000 |

</details>

<details>
<summary>tests.test_tools — 33 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_catalog_is_single_source_of_truth | PASS | 0.001 |
| test_invalid_arguments_never_prompt[unknown-arguments0] | PASS | 0.001 |
| test_invalid_arguments_never_prompt[write_file-arguments1] | PASS | 0.002 |
| test_invalid_arguments_never_prompt[write_file-arguments2] | PASS | 0.003 |
| test_invalid_arguments_never_prompt[list_directory-arguments3] | PASS | 0.001 |
| test_invalid_arguments_never_prompt[patch_file-arguments4] | PASS | 0.001 |
| test_invalid_arguments_never_prompt[patch_file-arguments5] | PASS | 0.001 |
| test_invalid_arguments_never_prompt[execute_command-arguments6] | PASS | 0.001 |
| test_invalid_arguments_never_prompt[execute_command-arguments7] | PASS | 0.001 |
| test_invalid_arguments_never_prompt[execute_command-arguments8] | PASS | 0.001 |
| test_invalid_arguments_never_prompt[run_tests-arguments9] | PASS | 0.001 |
| test_defaults_are_applied_without_mutating_input | PASS | 0.000 |
| test_status_and_system_info | PASS | 0.001 |
| test_text_operations_preserve_content_and_line_endings | PASS | 0.050 |
| test_make_dir_list_directory_and_append_missing | PASS | 0.026 |
| test_write_can_disable_missing_parent_creation | PASS | 0.014 |
| test_read_file_rejects_fifo | PASS | 0.002 |
| test_write_permission_denial_preserves_existing_file | PASS | 0.009 |
| test_delete_directory_requires_explicit_recursion | PASS | 0.008 |
| test_declared_risk_cannot_be_downgraded | PASS | 0.002 |
| test_network_metadata_forces_high_risk | PASS | 0.001 |
| test_prompt_cannot_mutate_prepared_arguments | PASS | 0.022 |
| test_command_captures_output_and_working_directory | PASS | 0.052 |
| test_command_string_with_quoted_arguments | PASS | 0.058 |
| test_command_nonzero_exit | PASS | 0.047 |
| test_command_timeout_captures_partial_output | PASS | 0.509 |
| test_command_timeout_stops_child_process | PASS | 1.505 |
| test_command_timeout_cannot_exceed_configured_budget | PASS | 0.005 |
| test_command_workspace_paths_checked_before_prompt | PASS | 0.011 |
| test_command_denied_does_not_run | PASS | 0.006 |
| test_python_syntax_check_never_executes_code | PASS | 0.005 |
| test_run_tests_is_high_risk_and_runs_local_tests[pytest] | PASS | 0.318 |
| test_run_tests_is_high_risk_and_runs_local_tests[unittest] | PASS | 0.091 |

</details>

<details>
<summary>tests.test_voice — 9 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_voice_messages_are_validated_and_level_is_bounded | PASS | 0.000 |
| test_capture_stops_after_speech_and_silence | PASS | 0.001 |
| test_subtitles_stay_in_readable_utterances | PASS | 0.000 |
| test_device_rate_resampling_preserves_duration | PASS | 0.001 |
| test_runtime_rejects_missing_assets_without_downloading | PASS | 0.001 |
| test_recognition_retries_unclear_speech_once_but_not_silence | PASS | 0.001 |
| test_overloaded_microphone_requests_a_retry_without_decoding | PASS | 0.000 |
| test_speaking_subtitles_follow_actual_playback_chunks | PASS | 0.000 |
| test_voice_session_transcript_creates_a_plan_and_speaks_summary | PASS | 0.218 |

</details>

<details>
<summary>tests.test_voice_extras — 3 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_piper_explicit_voice_and_auto_fallback | PASS | 0.034 |
| test_wake_frame_threshold_and_reset | PASS | 0.001 |
| test_wake_microphone_frames_and_close | PASS | 0.001 |

</details>

<details>
<summary>tests.test_web — 7 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_web_optional_and_high_consent | PASS | 0.003 |
| test_web_extracts_bounded_html_and_does_not_follow_redirects | PASS | 0.002 |
| test_web_invalid_url_rejected_before_consent[file:///etc/hosts] | PASS | 0.001 |
| test_web_invalid_url_rejected_before_consent[https://me:pass@example.org] | PASS | 0.001 |
| test_web_invalid_url_rejected_before_consent[https://example.org/#x] | PASS | 0.001 |
| test_disabled_web_cannot_enter_new_plan_but_remains_loadable | PASS | 0.001 |
| test_web_rejects_binary_content_and_caps_download_bytes | PASS | 0.001 |

</details>

<details>
<summary>tests.test_windows_compatibility — 9 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_native_link_creation_migrates_only_owned_legacy_shortcut | PASS | 0.024 |
| test_native_link_failure_preserves_existing_startup | PASS | 0.001 |
| test_windows_app_inventory_and_search_result_guard | PASS | 0.000 |
| test_winget_requests_exact_download_but_never_runs_installer | PASS | 0.001 |
| test_windows_link_hash_is_binary_safe | PASS | 0.000 |
| test_windowless_supervisor_uses_console_python_with_hidden_child | PASS | 0.007 |
| test_windows_search_opens_native_search_and_verifies_local_result | PASS | 0.001 |
| test_win32_foreground_handle_keeps_64_bit_value | PASS | 0.002 |
| test_stale_startup_readiness_is_cleared_before_retry | PASS | 0.002 |

</details>

<details>
<summary>tests.test_windows_executable_and_actions — 12 tests</summary>

| Case | Result | Seconds |
|---|---|---:|
| test_optional_windows_build_and_reuse | PASS | 0.013 |
| test_executable_build_failure_preserves_unmanaged_runtime | PASS | 0.002 |
| test_linux_setup_ignores_windows_executable_request | PASS | 0.081 |
| test_windows_runtime_shortcut_and_start_command | PASS | 0.073 |
| test_frozen_listener_runs_background_in_same_process | PASS | 0.001 |
| test_frozen_helper_uses_managed_python | PASS | 0.000 |
| test_direct_browser_search_does_not_request_more_permission | PASS | 0.001 |
| test_file_edits_are_explicit_scoped_and_do_not_prompt | PASS | 0.017 |
| test_browser_search_uses_visible_tab_and_encoded_query | PASS | 0.001 |
| test_duplicate_recent_selection_does_not_reopen | PASS | 0.002 |
| test_runtime_log_contains_timing_and_redacts_credentials | PASS | 0.002 |
| test_explicit_research_scope_does_not_reprompt_but_inferred_research_does | PASS | 0.003 |

</details>

<!-- HISTORY: [{"label":"Phase 11","passed":472},{"label":"Conversation","passed":481},{"label":"Voice tuning","passed":484},{"label":"Windows review","passed":493},{"label":"Direct actions","passed":505},{"label":"Voice part one","passed":520},{"label":"Run 1","passed":532,"failed":0,"seconds":30.32,"time":"2027-01-01T14:16:38+05:45"},{"label":"Run 2","passed":536,"failed":0,"seconds":48.22,"time":"2027-01-01T16:40:09+05:45"},{"label":"Run 3","passed":543,"failed":0,"seconds":31.13,"time":"2027-01-01T22:02:23+05:45"},{"label":"Run 4","passed":545,"failed":0,"seconds":36.22,"time":"2027-01-01T22:07:28+05:45"},{"label":"Run 5","passed":545,"failed":0,"seconds":36.29,"time":"2027-01-01T22:08:38+05:45"}] -->
<!-- RESULTS-END -->

## Live device acceptance

These checks use the actual Linux installation or an isolated installation on the same laptop. Synthetic speech and simulated Windows tests are identified separately.

| Check | Result | Recorded evidence |
|---|---|---|
| Fresh Linux install, upgrade and reinstall | Pass | Isolated plain-system-Python install 17.65 s, upgrade 5.05 s, reinstall 16.81 s. |
| Uninstall retain/delete/backup | Pass | Retention preserved learned data, deletion required confirmation, backup contained test fixture and project files survived. |
| Login greeting and hidden startup | Pass | User confirmed personalized greeting, no visible terminal or tray. |
| Wake and follow-up conversation | Pass | User confirmed normal conversation and Bye returned to standby. |
| Voice pace and self-awareness | Pass | User confirmed smoother speech and accurate self-description. |
| Settings by voice | Pass | User confirmed settings opened correctly. |
| Duplicate background launches | Pass | Two extra requests retained same supervisor PID and were logged. |
| Previous live File Manager launch | Pass | Native launcher opened File Manager through the visible desktop. |
| Current Brave active-window detection | Pass | The installed browser was recognized in the foreground and was not duplicated. |
| Current Calculator launcher | Pass | The first verification found one exact result and stopped when the pointer moved. Retest on the installed patch succeeded: search completed in 5.40 s, OCR click score 1.00, and Calculator's foreground window was verified 0.52 s after selection. |
| Roblox acquisition lookup | Pass | Live Flathub web search identified Sober, Quadra and Stud. All three IDs were cross-checked against the signed catalog. No package was downloaded. |
| Current installed patch | Pass | Four managed application-routing files updated and checked byte-for-byte; frontend listener restarted and reported ready. Existing settings and data preserved. |
| Persistent conversation debugging | Pass | Opt-in capture, turn correlation, credential redaction, rotation and logging controls tested. Installed listener restarted with persistent capture enabled and wrote a real session startup record. |
| Ollama model-cache recovery | Pass | User-level server initially listed zero models. Restored the existing selected 0.5B planning, 1.5B conversation and embedding model blobs from the readable system cache with verified SHA-256 digests. Local conversation completed in 14.18 s without internet access. |
| Spotify foreground search | Pass | Fresh closed-app test opened Spotify, typed and verified the exact recorded query. No music playback was initiated. Initial cold launch and search took about 47 s; smaller OCR regions and faster focus verification were subsequently added. |
| Brave launch and existing-window reuse | Pass | During authorized testing, Forge both brought an existing Brave window forward and later launched a closed Brave instance through the verified menu. Subsequent browser testing uses Firefox at the user's request. |
| Firefox browser search and duplicate prevention | Pass | Firefox launched and submitted a public Python documentation search in 10.70 s. The actual address bar showed the requested search and a rapid repeat reused the already-open results. |
| Firefox registered launcher recovery | Pass | Closed Firefox launched through Cinnamon's verified Run dialog in 7.10 s after the exact typed registered ID was observed. No Brave window or video was touched. |
| Installed log-driven update and readiness | Pass | All 18 installed doctor checks passed, including the three recovered Ollama models, offline voice assets, wake support, overlay and desktop control. The updated hidden listener restarted and wrote a fresh conversation session record with persistent logging still enabled. |
| Real complex project planning | Pass | Default 0.5B Flask TODO API planned in 5.52 s, paused/resumed with completed source unchanged, generated tests and independent CRUD assertions passed. |
| Online fact research and recall | Pass | Two public sources verified, memory notification and offline recall passed in earlier acceptance. |
| Offline voice benchmark | Pass | Prior four-command synthetic benchmark recognized 4/4. Warm median TTS 2.00 s; ASR 1.14 s. |
| Voice foundation (isolated) | Pass | Six synthetic phrases recognized with existing Base Whisper. Short-frame resampling equivalent to existing output, 1.44–1.59× faster in a local component benchmark. |

## Pending acceptance

- [ ] Native Windows startup, optional Forge.exe build, visible desktop actions, upgrade and uninstall. See the local `WINDOWS_ACCEPTANCE_CHECKLIST.md`.
- [ ] Voice part two (paused at user request): integrate the isolated recognition foundation, calibration and real microphone acceptance when work resumes.
