"""Fail closed on missing/skipped Windows acceptance cases without rerunning the full suite.

The input is pytest's JUnit XML from a clean test run. Output is a sanitized list
of test names/statuses (not raw failure text, captures, paths or case data).
This is an AUTOMATED TEST-ONLY gate, not permission to release.
"""
import argparse
import json
import os
from pathlib import Path
import xml.etree.ElementTree as ET


_OWNER = "test_owner_data_transfer"
_ICS = "test_owner_transfer_ics"
_OWNER_CLASSES = {
    "test_signed_owner_actual_schema": "SignedOwnerTransferTests",
    "test_active_sync_denied": "SignedOwnerTransferTests",
    "test_unknown_trigger_denied": "SignedOwnerTransferTests",
    "test_modified_canonical_trigger_denied": "SignedOwnerTransferTests",
    "test_signed_lease_expiry_denied": "SignedOwnerTransferTests",
    "test_wrong_owner_denied": "SignedOwnerTransferTests",
    "test_import": "TransferTests",
    "test_wrong_owner": "TransferTests",
    "test_no_confirmation": "TransferTests",
    "test_expired": "TransferTests",
    "test_nonempty": "TransferTests",
    "test_incompatible_kad": "TransferTests",
    "test_external": "TransferTests",
    "test_failure_after_copy": "TransferTests",
    "test_lease_changes": "TransferTests",
}
_ICS_SUFFIXES = {
    "test_each_trigger_required_verbatim": ("",),
    "test_rejection_before_admission_or_copy": (
        "[extra-owner]", "[temporary]", "[extra-sync]", "[missing-owner]",
        "[case-shape]", "[scope-shape]", "[wrong-signature]", "[active-sync]"),
    "test_recipient_and_security_state_is_local": ("[commit]", "[rollback]"),
    "test_minimal_stage_does_not_admit_partial_schema": ("",),
}


REQUIRED = {
    # Real Chromium/CDP loopback fixtures, not optional substitutes.
    "test_w5b_browser_idle": (
        "test_window_closed_after_idle", "test_not_closed_while_busy_or_hold",
        "test_not_closed_on_form_login_captcha", "test_user_tab_keeps_window_only_program_tabs_closed",
        "test_handoff_holds_window_until_tab_closed", "test_ego_close_idle",
        "test_bridge_idle_respects_user_state",
    ),
    "test_w5b_kad_download": (
        "test_download_act_streams_and_replaces", "test_fetch_pdf_to_rejects_html_and_errors",
        "test_interrupted_transfer_leaves_no_file", "test_busy_target_saved_beside",
    ),
    "test_windows_browser_fault_gate": (
        "test_real_local_pdf_recheck_never_downloads_duplicate",
        "test_real_local_503_retries_are_bounded_and_tabs_close",
    ),
    "test_browser_failure_cleanup": (
        "test_chrome_exact_target_cleanup_retries_and_retains_marker",
        "test_ego_transient_close_failure_has_only_one_retry", "test_ego_user_control_does_not_retry",
        "test_service_immediate_cleanup_uses_existing_idle_guard",
        "test_monitor_aggregates_browser_failure_without_dropping_other_results",
        "test_foreign_blank_tab_keeps_own_window_open",
    ),
    "test_portal_failure_cleanup": (
        "test_login_gives_up_after_three_lost_connections",
        "test_otp_handoff_preserves_visible_authentication_tab",
        "test_gas_history_uses_separate_login_at_most_once",
        "test_mos_lk_login_runs_only_after_temporary_tab_closed",
        "test_mos_captcha_over_stale_card_is_not_accepted",
    ),
    "test_kad_p0_integrity": (
        "test_kad_parser_uses_document_not_chronology_id_and_rejects_foreign",
        "test_pdf_must_end_in_eof_and_have_pdf_version",
        "test_cached_receipt_recovery_checks_all_siblings_before_first_free",
        "test_publish_reuses_only_byte_identical_existing_pdf_after_interrupted_receipt",
        "test_pdf_viewer_fallback_has_hard_limit_and_rejects_original",
        "test_network_act_failure_is_bounded",
        "test_unique_legacy_id_is_rekeyed_without_losing_saved_path",
        "test_failed_chronology_has_partial_check_status_not_success",
        "test_telegram_xlsx_uses_same_unknown_time_label",
        "test_analysis_is_local_even_when_external_ai_configured",
        "test_apply_card_clears_only_expired_nearest_hearing",
    ),
    "test_kad_live": ("test_expanded_publish_info_and_judges","test_today_unknown_or_invalid_time_is_not_lost"),
    "test_arb_participants": (
        "test_kad_parses_500_occurrences_including_same_name_same_role_and_inn",
        "test_participants_snapshot_import_and_recheck_preserve_every_occurrence",
        "test_repeated_check_no_writes_and_empty_card_preserves_last_good_participants",
        "test_no_name_only_merge_or_applicant_guess_and_cross_case_update_rejected",
        "test_500_participant_ui_role_filter_search_and_duplicate_identity",
        "test_shorter_site_result_is_flagged_and_local_records_preserved",
    ),
    "test_participant_display": ("test_large_kad_compact_summary_counts_occurrences_without_names",
                                 "test_same_surnames_not_collapsed_in_small_registry_summary"),
    "test_cabinet_link_integrity": (
        "test_mos_manual_link_survives_refresh_and_unlink_returns_strict_auto",
        "test_gas_sync_multi_entry_manual_and_unknown_never_use_stale_card",
        "test_gas_deadline_not_closed_in_heuristic_unconfirmed_chain",
        "test_additive_mos_manual_migration_preserves_old_rows",
        "test_case_picker_requires_explicit_row_for_manual_binding",
        "test_mos_duplicate_official_id_needs_manual_choice_even_with_one_matching_person",
        "test_mos_and_gas_ui_callbacks_use_explicit_picker_and_save_manual_link",
        "test_stale_mos_picker_cannot_bind_changed_record",
        "test_case_picker_revalidates_destination_identity_after_edit",
    ),
    "test_gas_receipt_origin": (
        "test_invalid_receipt_urls_never_open_authorized_browser",
        "test_receipt_relative_path_normalized_and_credentialed_fetch_disallows_redirect",
        "test_save_files_skips_unverified_history_links_and_preserves_receipt_flow",
    ),
    "test_service_lifecycle": (
        "test_quit_pool_parks_queue_without_cancelling_active_write",
        "test_actual_shutdown_cancels_queue_and_signals_active_not_killing_it",
        "test_service_quit_cancel_resumes_same_scheduler_then_actual_exit",
        "test_system_exit_reports_incomplete_operation_without_force_kill",
    ),
    "test_docsearch": ("test_default_settings_and_start_do_not_launch_component",
                       "test_explicit_start_requires_successful_setup",
                       "test_install_verifies_checksum_and_replaces_old_bundle"),
    "test_resources": ("test_browser_closed_only_if_ours", "test_economy_default"),
    "test_w2d_icons": ("test_app_icon_pixel_identical",
                       "test_commercial_icon_uses_exact_ico_and_preserves_unread_badge",
                       "test_commercial_icon_missing_asset_never_falls_back_to_personal"),
    "test_client_directory_shared_restart": (
        "test_monitored_shared_edit_survives_restart", "test_shared_edit_revokes_other_role_window"),
    "test_support_stage_ui": (
        "test_mail_unavailable_even_after_consent", "test_direct_exact_ack",
        "test_direct_wrong_echo", "test_local_file_is_explicit_and_unsubmitted"),
    "test_commercial_first_creation": ("test_real_database_first_creation_and_reopen",),
    "test_client_directory_conflict_notice": ("test_conflict_notice_only_for_discarded_edit",),
    _OWNER: tuple(_OWNER_CLASSES),
    _ICS: tuple(_ICS_SUFFIXES),
    "test_native_registration_integration_v2": ("test_native_register_reset_use_real_v2_contract",),
}


_SHARED_WINDOW=("test_client_directory_shared_restart","test_shared_edit_revokes_other_role_window")
_CONFLICT=("test_client_directory_conflict_notice","test_conflict_notice_only_for_discarded_edit")
_NATIVE_V2=("test_native_registration_integration_v2","test_native_register_reset_use_real_v2_contract")
_EXACT_SUFFIXES={
    _SHARED_WINDOW: ("[preview]","[draft]"),
    _CONFLICT: ("[dirty]","[untouched]","[undo]","[cancelled]","[revoked]"),
    _NATIVE_V2: ("",),
    **{(_OWNER,name): ("",) for name in _OWNER_CLASSES},
    **{(_ICS,name): labels for name,labels in _ICS_SUFFIXES.items()},
}
MIN_INSTANCES={_SHARED_WINDOW:2, _CONFLICT:5,
               **{(_ICS,name): len(labels) for name,labels in _ICS_SUFFIXES.items()},
               ("test_w5b_browser_idle","test_not_closed_on_form_login_captcha"):6,
               ("test_w5b_browser_idle","test_bridge_idle_respects_user_state"):4}


def _complete(key, instances):
    if len(instances)<MIN_INSTANCES.get(key,1):
        return False
    if key in _EXACT_SUFFIXES:
        expected=[key[1]+suffix for suffix in _EXACT_SUFFIXES[key]]
        return sorted(instances)==sorted(expected)
    return True


_UNITTEST_CLASSES={
    "test_support_stage_ui":"SupportStageTests",
    "test_commercial_first_creation":"FreshStart",
}


def check_required(root, required=REQUIRED):
    found={}
    for tc in root.iter("testcase"):
        parts=(tc.get("classname") or "").split(".")
        modules=[part for part in parts if part in required]
        if len(modules)!=1:
            continue
        module=modules[0]
        instance=tc.get("name") or ""
        name=instance.split("[",1)[0]
        if name not in required[module]:
            continue
        # Owner transfer methods belong to two different unittest classes.
        cls=_OWNER_CLASSES.get(name) if module==_OWNER else _UNITTEST_CLASSES.get(module)
        suffix=[module,cls] if cls else [module]
        if parts[-len(suffix):]!=suffix:
            continue
        if tc.find("failure") is not None or tc.find("error") is not None:
            status="FAILED"
        elif tc.find("skipped") is not None:
            status="SKIPPED"
        else:
            status="PASS"
        found.setdefault((module,name),[]).append((instance,status))
    rows=[]
    for module,names in required.items():
        for name in names:
            cases=found.get((module,name),[])
            statuses=[status for _,status in cases]
            status=("MISSING" if not _complete((module,name),[case for case,_ in cases]) else "PASS" if all(s=="PASS" for s in statuses)
                    else "FAILED" if "FAILED" in statuses else "SKIPPED")
            rows.append({"test":f"{module}::{name}","status":status,"instances":len(statuses)})
    result={"scope":"WINDOWS TEST ONLY - automated required cases; no release authorization",
            "passed":all(row["status"]=="PASS" for row in rows),"required":rows}
    if _NATIVE_V2[1] in required.get(_NATIVE_V2[0],()):
        # XML identifies the case, but cannot establish which server code ran.
        result["v2_fixture_requirement"]={
            "separate_source_evidence_required":True,
            "fixture":"server/tests/test_public_free_registration.py",
            "commit":"2d69f8908faa2b8226b58b53f7be9629a2b712a5",
            "tree":"2ceb1184f2659eff3d6bdf9ca4653ff3da8feb4b",
        }
    return result


def required_node_key(nodeid, required=REQUIRED):
    """Sanitized module/function identifier from pytest nodeid, never parameter values."""
    path,separator,tail=nodeid.replace("\\","/").partition("::")
    if not separator:
        return None
    module=Path(path).stem
    name=tail.split("[",1)[0].split("::")[-1]
    if module==_OWNER:
        if name not in _OWNER_CLASSES or tail.split("[",1)[0]!=_OWNER_CLASSES[name]+"::"+name:
            return None
    elif (module,name) in _EXACT_SUFFIXES and "::" in tail.split("[",1)[0]:
        return None
    return (module,name) if name in required.get(module,()) else None


def missing_collected(nodeids, required=REQUIRED):
    instances={}
    for nodeid in nodeids:
        key=required_node_key(nodeid,required)
        if key:
            _,bracket,params=nodeid.partition("[")
            instances.setdefault(key,[]).append(key[1]+bracket+params)
    return [f"{module}::{name}" for module,names in required.items() for name in names
            if not _complete((module,name),instances.get((module,name),[]))]


# Enabled only by the explicit full Windows workflow, never by ordinary pytest
# or a developer rerunning a small local subset.
def _full_acceptance():
    return os.environ.get("COURTMON_ACCEPTANCE_FULL")=="1"


_session=None


def pytest_sessionstart(session):
    global _session
    if _full_acceptance():
        _session=session


def pytest_collection_modifyitems(config, items):
    if not _full_acceptance():
        return
    import pytest
    missing=missing_collected([item.nodeid for item in items])
    if missing:
        raise pytest.UsageError("Windows acceptance tests missing from collection: "+", ".join(missing))
    # Stable sort; run mandatory cases first and run each only once.
    items.sort(key=lambda i: required_node_key(i.nodeid) is None)


def pytest_runtest_logreport(report):
    if not _full_acceptance() or _session is None:
        return
    key=required_node_key(report.nodeid)
    if key and (report.failed or report.skipped):
        # Let pytest finish teardown of the current test; do not throw inside
        # the hook and leave its browser/profile open. Save a partial JUnit.
        _session.shouldstop="Required Windows acceptance test failed/skipped: "+"::".join(key)


def pytest_sessionfinish(session, exitstatus):
    global _session
    if _session is session:
        _session=None


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("junit",type=Path)
    ap.add_argument("--output",type=Path,required=True)
    args=ap.parse_args(argv)
    try:
        # A report generated by pytest on the isolated runner, not arbitrary remote XML.
        result=check_required(ET.parse(args.junit).getroot())
    except (OSError,ET.ParseError) as ex:
        result={"scope":"WINDOWS TEST ONLY","passed":False,"error":type(ex).__name__}
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    if result["passed"]:
        print(f"Required Windows acceptance cases PASS: {len(result['required'])}")
        return 0
    for row in result.get("required",[]):
        if row["status"]!="PASS":
            print(f"{row['status']}: {row['test']}")
    return 1


if __name__=="__main__":
    raise SystemExit(main())
