"""Offline unit checks for the test-only Windows acceptance harness."""
import socket
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from tools.packaging import acceptance_network_guard as guard
from tools.packaging import locked_resource_probe as probe
from tools.packaging import windows_acceptance_report as report


def test_required_junit_cannot_silently_skip_or_omit_cases():
    required={"test_browser":("test_local","test_other")}
    root=ET.fromstring("""
    <testsuites><testsuite>
      <testcase classname="tests.test_browser" name="test_local[1]"/>
      <testcase classname="tests.test_browser" name="test_local[2]"><skipped/></testcase>
    </testsuite></testsuites>""")
    result=report.check_required(root,required)
    assert not result["passed"]
    assert [r["status"] for r in result["required"]]==["SKIPPED","MISSING"]


def test_required_junit_reports_only_names_and_pass_status():
    root=ET.fromstring('<testsuite><testcase classname="tests.test_browser" name="test_local"><system-out>private data</system-out></testcase></testsuite>')
    result=report.check_required(root,{"test_browser":("test_local",)})
    assert result["passed"] and "private data" not in repr(result)
    root=ET.fromstring('<testsuite><testcase classname="tests.test_browser" name="test_local"><failure>secret</failure></testcase></testsuite>')
    result=report.check_required(root,{"test_browser":("test_local",)})
    assert not result["passed"] and result["required"][0]["status"]=="FAILED" and "secret" not in repr(result)


def test_required_real_browser_parametrizations_all_present():
    root=ET.fromstring('<testsuite><testcase classname="tests.test_w5b_browser_idle" name="test_not_closed_on_form_login_captcha[1]"/></testsuite>')
    result=report.check_required(root,{"test_w5b_browser_idle":("test_not_closed_on_form_login_captcha",)})
    assert not result["passed"] and result["required"][0]["status"]=="MISSING"


def test_acceptance_socket_guard_denies_external_before_connect():
    sock=SimpleNamespace(family=socket.AF_INET)
    guard._check(sock,("127.0.0.1",1234))
    guard._check(SimpleNamespace(family=socket.AF_INET6),("::1",1234,0,0))
    with pytest.raises(OSError,match="non-loopback"):
        guard._check(sock,("kad.arbitr.ru",443))
    with pytest.raises(OSError,match="non-loopback"):
        guard._check(sock,("192.0.2.1",443))
    assert guard._loopback("localhost") and not guard._loopback("example.invalid")
    assert guard._loopback("::ffff:127.0.0.1")
    assert not guard._loopback("::ffff:192.0.2.1")


def test_collection_checks_exact_required_nodes_and_parameter_count():
    required={"test_browser":("test_local","test_other")}
    assert report.required_node_key("tests/test_browser.py::test_local[private::value]",required)==("test_browser","test_local")
    assert report.required_node_key("tests/test_browser.py::test_not_required",required) is None
    assert report.missing_collected(["tests/test_browser.py::test_local[1]"],required)==["test_browser::test_other"]


def test_full_gate_collection_orders_required_once(monkeypatch):
    monkeypatch.setenv("COURTMON_ACCEPTANCE_FULL","1")
    nodes=[]
    for m,names in report.REQUIRED.items():
        for n in names:
            count=report.MIN_INSTANCES.get((m,n),1)
            suffixes=report._EXACT_SUFFIXES.get((m,n),[""] if count==1 else [f"[{i}]" for i in range(count)])
            cls=report._OWNER_CLASSES[n]+"::" if m==report._OWNER else ""
            nodes.extend(SimpleNamespace(nodeid=f"tests/{m}.py::{cls}{n}{s}") for s in suffixes)
    assert sum(map(len,report.REQUIRED.values()))==97
    assert len(nodes)==118
    unrelated=SimpleNamespace(nodeid="tests/test_other.py::test_misc")
    items=[unrelated,*nodes]
    report.pytest_collection_modifyitems(None,items)
    assert items==[*nodes,unrelated]
    with pytest.raises(pytest.UsageError,match="missing from collection"):
        report.pytest_collection_modifyitems(None,[unrelated])


def test_full_gate_stops_only_on_required_skip_without_raising(monkeypatch):
    monkeypatch.setenv("COURTMON_ACCEPTANCE_FULL","1")
    session=SimpleNamespace(shouldstop=False)
    monkeypatch.setattr(report,"_session",session)
    report.pytest_sessionstart(session)
    try:
        report.pytest_runtest_logreport(SimpleNamespace(nodeid="tests/test_irrelevant.py::test_skip",
                                                       failed=False,skipped=True))
        assert not session.shouldstop
        report.pytest_runtest_logreport(SimpleNamespace(nodeid="tests/test_docsearch.py::test_explicit_start_requires_successful_setup",
                                                       failed=False,skipped=True))
        assert "test_docsearch::test_explicit_start_requires_successful_setup" in session.shouldstop
    finally:
        report.pytest_sessionfinish(session,1)


def test_locked_probe_does_not_make_missing_memory_counter_zero():
    rows={(1,1.0):{"name":"courtmonitor.exe","private_bytes":100,"working_set_bytes":50,"uss_bytes":20,
                    "private_working_set_bytes":None,"cpu_seconds":1.0}}
    result=probe.summarize(rows)
    assert result["private_bytes"]==100 and result["private_working_set_bytes"] is None
    assert result["process_count"]==1 and not probe.forbidden_children(rows)
    rows[(2,2.0)]={"name":"chrome.exe"}
    assert probe.forbidden_children(rows)==["chrome.exe"]
    assert probe.summarize(rows)["private_bytes"] is None


def test_locked_probe_never_compares_cpu_across_changed_process_identities():
    a={(1,1.0):{"cpu_seconds":1.0}}
    b={(1,2.0):{"cpu_seconds":2.0}}
    assert probe.cpu_percent(a,b,10) is None
    assert probe.cpu_percent(a,{(1,1.0):{"cpu_seconds":2.0}},10)>0


def test_locked_probe_observes_intermediate_forbidden_child_and_retains_identity(monkeypatch):
    root=(1,1.0)
    child=(2,2.0)
    normal={root:{"name":"courtmonitor.exe"}}
    transient=normal|{child:{"name":"kensaku.exe"}}
    snapshots=iter([normal,transient,normal])
    calls=[]
    def sample(roots, *, metrics=True):
        calls.append(metrics)
        return next(snapshots)
    ticks=iter([0.,0.,.25,.5])
    monkeypatch.setattr(probe,"sample_tree",sample)
    monkeypatch.setattr(probe.time,"monotonic",lambda:next(ticks))
    monkeypatch.setattr(probe.time,"sleep",lambda delay:None)
    tracked=set()
    forbidden=set()
    result=probe.observe_idle({"--mcp":root},normal,tracked,forbidden,.5)
    assert tracked=={root,child} and forbidden=={"kensaku.exe"}
    assert result=={"idle_identity_stable":False,"idle_observations":3,
                    "peak_observed_process_count":2}
    assert calls==[False,False,False]  # no repeated USS or WMI queries


def test_locked_probe_stable_idle_does_not_invent_children(monkeypatch):
    root=(1,1.0)
    normal={root:{"name":"courtmonitor.exe"}}
    monkeypatch.setattr(probe,"sample_tree",lambda roots, metrics=False:normal)
    ticks=iter([0.,0.,.25])
    monkeypatch.setattr(probe.time,"monotonic",lambda:next(ticks))
    monkeypatch.setattr(probe.time,"sleep",lambda delay:None)
    tracked=set()
    forbidden=set()
    result=probe.observe_idle({"--mcp":root},normal,tracked,forbidden,.25)
    assert tracked=={root} and not forbidden
    assert result["idle_identity_stable"] and result["idle_observations"]==2


def test_locked_probe_rejects_reused_or_missing_root_identity(monkeypatch):
    monkeypatch.setattr(probe,"_same_process",lambda identity:None)
    with pytest.raises(RuntimeError,match="launcher exited"):
        probe.sample_tree({"--mcp":(1,1.0)},metrics=False)


def test_actual_test_manifest_boundary_uses_independent_key_and_origin(monkeypatch):
    import base64
    import json
    from datetime import datetime, timedelta, timezone
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from tools.packaging import commercial_ci_check as packaging
    signed=packaging.signed_updates
    key=Ed25519PrivateKey.generate()
    public=key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo)
    url="https://updates.example.invalid/latest.json"
    monkeypatch.setattr(signed,"config",lambda:(public,url))
    now=datetime.now(timezone.utc)
    payload={"format":signed.FORMAT,"channel":signed.CHANNEL,"version":"0.1.0","build":1,
             "issued_at":now.strftime("%Y-%m-%dT%H:%M:%SZ"),
             "expires_at":(now+timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "assets":{kind:{"url":f"https://updates.example.invalid/test.{ext}",
                             "size":signed.MIN_ASSET,"sha256":"0"*64}
                       for kind,ext in (("exe","exe"),("package","zip"))}}
    raw=json.dumps({"payload":payload,"signature":base64.b64encode(key.sign(signed.canonical(payload))).decode()}).encode()
    packaging.verify_test_manifest_boundary(raw)  # real cryptographic verification, no network
    # If verification mistakenly ignored origin and key, acceptance must fail closed.
    monkeypatch.setattr(signed,"verify_manifest",lambda *a,**kw:payload)
    with pytest.raises(RuntimeError,match="trust boundary"):
        packaging.verify_test_manifest_boundary(raw)


def test_packaging_smoke_local_vm_requires_exact_explicit_marker():
    from tools.packaging import commercial_ci_check as packaging
    ok=SimpleNamespace(read_text=lambda **kw:packaging.VM_MARKER+"\n")
    no=SimpleNamespace(read_text=lambda **kw:"wrong marker")
    assert packaging.require_runner_context(ok,platform="nt",environ={}) is True
    assert packaging.require_runner_context(None,platform="nt",
        environ={"GITHUB_ACTIONS":"true","GITHUB_REF":packaging.TEST_REF}) is False
    for marker,platform,env in (
        (None,"nt",{}),(no,"nt",{}),(ok,"posix",{}),
        (ok,"nt",{"GITHUB_ACTIONS":"true","GITHUB_REF":packaging.TEST_REF}),
        (None,"nt",{"GITHUB_ACTIONS":"true","GITHUB_REF":"refs/heads/main"}),
    ):
        with pytest.raises(RuntimeError):
            packaging.require_runner_context(marker,platform=platform,environ=env)


def test_packaging_smoke_refuses_existing_install_data_and_inherited_home(monkeypatch):
    from pathlib import Path
    from tools.packaging import commercial_ci_check as packaging
    local,docs=Path("synthetic-local"),Path("synthetic-docs")
    monkeypatch.setattr(packaging.os.path,"lexists",lambda path:False)
    packaging.require_clean_profile(local,docs,{})
    for path in (local/"CourtMonitor",local/"CourtMonitor-commercial",
                 docs/"Мониторинг дел",docs/"Мониторинг дел (CourtMonitor Commercial)"):
        monkeypatch.setattr(packaging.os.path,"lexists",lambda candidate:candidate==path)
        with pytest.raises(RuntimeError,match="installation or data"):
            packaging.require_clean_profile(local,docs,{})
    monkeypatch.setattr(packaging.os.path,"lexists",lambda path:False)
    for name in ("COURTMON_HOME","COURTMON_COMMERCIAL_HOME"):
        with pytest.raises(RuntimeError,match="home overrides"):
            packaging.require_clean_profile(local,docs,{name:"not-a-clean-home"})


def test_public_metadata_requires_canonical_distinct_public_keys_and_exact_bytes():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from tools.packaging import commercial_ci_check as packaging
    key=Ed25519PrivateKey.generate()
    pub=lambda k:k.public_key().public_bytes(serialization.Encoding.PEM,
                                             serialization.PublicFormat.SubjectPublicKeyInfo)
    lic=pub(key)
    upd=pub(Ed25519PrivateKey.generate())
    as_file=lambda value:SimpleNamespace(read_bytes=lambda:value)
    cfg=SimpleNamespace(SERVER_PUBLIC_KEY_PEM=lic,UPDATE_PUBLIC_KEY_PEM=upd)
    packaging.verify_public_metadata(as_file(lic),as_file(upd),cfg)
    with pytest.raises(RuntimeError,match="metadata mismatch"):
        packaging.verify_public_metadata(as_file(lic+b"trailing"),as_file(upd),cfg)
    with pytest.raises(RuntimeError,match="metadata mismatch"):
        packaging.verify_public_metadata(as_file(lic),as_file(upd+b"trailing"),cfg)
    priv=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption())
    cfg.SERVER_PUBLIC_KEY_PEM=priv
    with pytest.raises(ValueError):
        packaging.verify_public_metadata(as_file(priv),as_file(upd),cfg)


def _synthetic_install_identity():
    from tools.packaging import commercial_ci_check as pkg
    root=r"C:\Synthetic\Local\CourtMonitor-commercial"
    link=r"C:\Synthetic\Programs\CourtMonitor — коммерческая версия.lnk"
    return root,{"expected":link,
                 "links":[{"path":link,"target":root+r"\CourtMonitor.exe","arguments":"",
                           "app_id":pkg.APP_USER_MODEL_ID}],
                 "registrations":[{"key":"{B7E3B2B4-7B4E-4C2E-9E3B-COURTMONCOMM01}_is1",
                                   "name":pkg.APP_NAME,"location":root+"\\",
                                   "uninstall":'"'+root+r'\unins000.exe"'}]}


def test_install_identity_fixed_launcher_and_registry_across_versions():
    from copy import deepcopy
    from tools.packaging import commercial_ci_check as pkg
    root,state=_synthetic_install_identity()
    identity=pkg.validate_install_identity(state,root)
    same=deepcopy(state)
    same["links"][0]["target"]=same["links"][0]["target"].lower()
    same["registrations"][0]["location"]=root
    assert pkg.validate_install_identity(same,root)==identity
    assert pkg.validate_install_identity({"links":[],"registrations":[]},root,uninstalled=True) is None
    with pytest.raises(RuntimeError,match="after uninstall"):
        pkg.validate_install_identity(state,root,uninstalled=True)


@pytest.mark.parametrize("change",["version_target","duplicate_link","new_app_id","arguments",
                                   "duplicate_registration","stable_registry","other_root","wrong_uninstaller"])
def test_install_identity_rejects_version_shortcut_and_new_registration(change):
    from tools.packaging import commercial_ci_check as pkg
    root,state=_synthetic_install_identity()
    if change=="version_target":
        state["links"][0]["target"]=root+r"\versions\0.70.0-b1002\CourtMonitor-0.70.0-b1002.exe"
    elif change=="duplicate_link":
        state["links"].append(dict(state["links"][0]))
    elif change=="new_app_id":
        state["links"][0]["app_id"]=pkg.APP_USER_MODEL_ID+".1002"
    elif change=="arguments":
        state["links"][0]["arguments"]="--demo"
    elif change=="duplicate_registration":
        state["registrations"].append(dict(state["registrations"][0]))
    elif change=="stable_registry":
        state["registrations"][0]["key"]="{B7E3B2B4-7B4E-4C2E-9E3B-COURTMON54000}_is1"
    elif change=="other_root":
        state["registrations"][0]["location"]=r"C:\Synthetic\Local\CourtMonitor"
    elif change=="wrong_uninstaller":
        state["registrations"][0]["uninstall"]=root+r"\versions\unins000.exe"
    with pytest.raises(RuntimeError):
        pkg.validate_install_identity(state,root)


def test_commercial_russian_display_name_preserves_technical_scope(monkeypatch):
    from pathlib import Path
    from courtmon import author, product_scope as scope
    from tools.packaging import commercial_ci_check as packaging
    monkeypatch.setattr(scope,"commercial",lambda:True)
    label="CourtMonitor — коммерческая версия"
    assert scope.display_name()==label==packaging.APP_NAME
    assert scope.product_name()=="CourtMonitor-commercial"
    assert scope.app_user_model_id()=="Danchenko.CourtMonitor.Commercial"
    assert scope.run_value()=="CourtMonitorCommercial"
    assert label in author.about_html("0.70.0") and label in author.version_info("0.70.0",1001)
    installer=(Path(__file__).resolve().parents[1]/"installer"/"CourtMonitor.iss").read_text(encoding="utf-8-sig")
    assert f'#define MyAppName "{label}"' in installer
    assert "AppId={{B7E3B2B4-7B4E-4C2E-9E3B-COURTMONCOMM01}}" in installer
    monkeypatch.setattr(scope,"commercial",lambda:False)
    assert scope.display_name()=="Мониторинг судебных дел"
    assert scope.product_name()=="CourtMonitor"
    assert scope.app_user_model_id()=="Danchenko.CourtMonitor"
    assert scope.run_value()=="CourtMonitor"
    assert "<b>Мониторинг судебных дел</b> (CourtMonitor)" in author.about_html("0.69.3")
    assert label not in author.version_info("0.69.3",211)


def test_commercial_icon_assets_selected_in_all_packaging_paths():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/commercial-audit-test.yml").read_text(encoding="utf-8")
    personal = (root / ".github/workflows/build.yml").read_text(encoding="utf-8")
    installer = (root / "installer/CourtMonitor.iss").read_text(encoding="utf-8-sig")
    resource = (root / "launcher/launcher.rc").read_text(encoding="utf-8-sig")
    local = (root / "docs/COMMERCIAL_WINDOWS_VM_CHECKLIST.md").read_text(encoding="utf-8")
    assert workflow.count('--icon assets/app_commercial.ico --add-data "assets/app_commercial.ico;assets"') == 2
    assert "rc /nologo /d CM_COMMERCIAL" in workflow and "rc /nologo /d CM_COMMERCIAL" in local
    assert '--icon assets/app_commercial.ico --add-data "assets/app_commercial.ico;assets"' in local
    assert '#ifdef CommercialBuild\nSetupIconFile=..\\assets\\app_commercial.ico\n#else\nSetupIconFile=..\\assets\\app.ico\n#endif' in installer
    assert '#ifdef CM_COMMERCIAL\n1 ICON "..\\\\assets\\\\app_commercial.ico"\n#else\n1 ICON "..\\\\assets\\\\app.ico"\n#endif' in resource
    # The inherited personal workflow is intentionally disabled on this branch.
    assert personal == """name: Commercial source candidate - legacy release disabled

# This branch contains commercial code. Never publish personal assets from it.
# Intentionally no push/tag trigger and no token with write permissions.
on:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  release-disabled:
    runs-on: ubuntu-latest
    steps:
      - name: Stop inherited personal release path
        run: |
          echo "This commercial candidate has no publication workflow."
          echo "Use the separately reviewed commercial release contract; no release was created."
          exit 1
"""


def test_installed_commercial_icon_requires_exact_asset_bytes(tmp_path, monkeypatch):
    from tools.packaging import commercial_ci_check as pkg
    monkeypatch.setattr(pkg, "ROOT", tmp_path)
    source = tmp_path / "assets" / "app_commercial.ico"
    source.parent.mkdir()
    source.write_bytes(b"synthetic-icon")
    version = tmp_path / "version"
    target = version / "_internal" / "assets" / "app_commercial.ico"
    with pytest.raises(RuntimeError, match="ICO"):
        pkg.verify_commercial_icon(version)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"wrong-brand")
    with pytest.raises(RuntimeError, match="ICO"):
        pkg.verify_commercial_icon(version)
    target.write_bytes(source.read_bytes())
    pkg.verify_commercial_icon(version)


@pytest.mark.parametrize("classname,child,status", [
    ("tests.test_support_stage_ui.SupportStageTests", None, "PASS"),
    ("tests.test_support_stage_ui.SupportStageTests", "skipped", "SKIPPED"),
    ("tests.test_support_stage_ui.SupportStageTests", "failure", "FAILED"),
    ("tests.test_support_stage_ui_extra.SupportStageTests", None, "MISSING"),
    ("tests.test_support_stage_ui", None, "MISSING"),
    ("tests.test_support_stage_ui.FreshStart", None, "MISSING"),
    ("tests.test_support_stage_ui.SupportStageTests.extra", None, "MISSING"),
    ("tests.test_support_stage_ui.unrelated.SupportStageTests", None, "MISSING"),
    ("tests.test_commercial_first_creation.test_support_stage_ui.SupportStageTests", None, "MISSING"),
    ("tests.test_support_stage_ui.test_support_stage_ui", None, "MISSING"),
    ("test_support_stage_ui.test_commercial_first_creation.SupportStageTests", None, "MISSING"),
])
def test_required_dotted_class(classname,child,status):
    support="test_support_stage_ui"
    fresh="test_commercial_first_creation"
    method="test_real_database_first_creation_and_reopen"
    assert method in report.REQUIRED[fresh]
    assert {"test_mail_unavailable_even_after_consent","test_direct_exact_ack",
            "test_direct_wrong_echo","test_local_file_is_explicit_and_unsubmitted"} <= set(report.REQUIRED[support])
    root=ET.Element("testsuite")
    tc=ET.SubElement(root,"testcase",classname=classname,name="test_direct_exact_ack")
    if child:
        ET.SubElement(tc,child).text="private"
    ET.SubElement(root,"testcase",classname="tests.test_commercial_first_creation.FreshStart",name=method)
    result=report.check_required(root,{support:("test_direct_exact_ack",),fresh:(method,)})
    assert [r["status"] for r in result["required"]]==[status,"PASS"]
    assert result["passed"]==(status=="PASS") and "private" not in repr(result)


@pytest.mark.parametrize("modes,status", [
    (["preview","draft"],"PASS"), (["preview"],"MISSING"),
    (["draft","draft"],"MISSING"), (["preview","other"],"MISSING"),
])
def test_required_shared_window_modes(modes,status):
    module="test_client_directory_shared_restart"
    name="test_shared_edit_revokes_other_role_window"
    assert {name,"test_monitored_shared_edit_survives_restart"} <= set(report.REQUIRED[module])
    assert report.MIN_INSTANCES[module,name]==2
    required={module:(name,)}
    root=ET.Element("testsuite")
    nodes=[]
    for mode in modes:
        case=f"{name}[{mode}]"
        ET.SubElement(root,"testcase",classname="tests."+module,name=case)
        nodes.append(f"tests/{module}.py::{case}")
    result=report.check_required(root,required)
    assert result["required"]==[{"test":module+"::"+name,"status":status,"instances":len(modes)}]
    assert result["passed"]==(status=="PASS")
    assert report.missing_collected(nodes,required)==([] if status=="PASS" else [module+"::"+name])


@pytest.mark.parametrize("classname", [
    "tests.test_browser.unrelated",
    "tests.test_browser.SupportStageTests",
    "tests.test_browser.unrelated.SomeClass",
])
def test_required_module_in_namespace_is_not_evidence(classname):
    root=ET.Element("testsuite")
    ET.SubElement(root,"testcase",classname=classname,name="test_local")
    result=report.check_required(root,{"test_browser":("test_local",)})
    assert not result["passed"]
    assert result["required"]==[{"test":"test_browser::test_local","status":"MISSING","instances":0}]


@pytest.mark.parametrize("module,name,labels", [
    ("test_client_directory_conflict_notice","test_conflict_notice_only_for_discarded_edit",
     ["[dirty]","[untouched]","[undo]","[cancelled]","[revoked]"]),
    ("test_native_registration_integration_v2","test_native_register_reset_use_real_v2_contract",[""]),
    ("test_owner_transfer_ics","test_each_trigger_required_verbatim",[""]),
    ("test_owner_transfer_ics","test_minimal_stage_does_not_admit_partial_schema",[""]),
    ("test_owner_transfer_ics","test_rejection_before_admission_or_copy",
     ["[extra-owner]","[temporary]","[extra-sync]","[missing-owner]",
      "[case-shape]","[scope-shape]","[wrong-signature]","[active-sync]"]),
    ("test_owner_transfer_ics","test_recipient_and_security_state_is_local",["[commit]","[rollback]"]),
    ("test_client_directory_shared_restart","test_shared_edit_revokes_other_role_window",["[preview]","[draft]"]),
])
@pytest.mark.parametrize("variant,status", [
    ("reverse","PASS"), ("missing","MISSING"), ("duplicate","MISSING"),
    ("extra","MISSING"), ("unknown","MISSING"), ("class","MISSING"),
    ("failure","FAILED"), ("error","FAILED"), ("skipped","SKIPPED"),
])
def test_required_exact_instances(module,name,labels,variant,status):
    assert name in report.REQUIRED[module]
    assert report.MIN_INSTANCES.get((module,name),1)==len(labels)
    required={module:(name,)}
    suffixes=list(reversed(labels))
    if variant=="missing":
        suffixes.pop()
    elif variant=="duplicate":
        suffixes.append(labels[0])
    elif variant=="extra":
        suffixes.append("[private]")
    elif variant=="unknown":
        suffixes[0]="[private]"
    root=ET.Element("testsuite")
    nodes=[]
    for suffix in suffixes:
        cls=".Unrelated" if variant=="class" else ""
        case=ET.SubElement(root,"testcase",classname="tests."+module+cls,name=name+suffix)
        nodes.append(f"tests/{module}.py::"+("Unrelated::" if cls else "")+name+suffix)
    if variant in ("failure","error","skipped"):
        ET.SubElement(case,variant).text="private"
    result=report.check_required(root,required)
    assert result["required"][0]["status"]==status
    assert result["passed"]==(status=="PASS") and "private" not in repr(result)
    assert report.missing_collected(nodes,required)==([module+"::"+name] if status=="MISSING" else [])
    if module=="test_native_registration_integration_v2":
        assert result["v2_fixture_requirement"]["separate_source_evidence_required"] is True


@pytest.mark.parametrize("name,cls", [
    ("test_signed_owner_actual_schema","SignedOwnerTransferTests"),
    ("test_import","TransferTests"),
])
@pytest.mark.parametrize("variant,status", [
    ("valid","PASS"), ("missing","MISSING"), ("duplicate","MISSING"),
    ("wrong","MISSING"), ("bare","MISSING"), ("nested","MISSING"),
    ("parameter","MISSING"), ("failure","FAILED"), ("error","FAILED"), ("skipped","SKIPPED"),
])
def test_owner_exact_method_class(name,cls,variant,status):
    module="test_owner_data_transfer"
    assert name in report.REQUIRED[module]
    required={module:(name,)}
    wrong="TransferTests" if cls=="SignedOwnerTransferTests" else "SignedOwnerTransferTests"
    classes={"wrong":[wrong],"bare":[],"nested":["Other",cls]}.get(variant,[cls])
    instance=name+("[private]" if variant=="parameter" else "")
    root=ET.Element("testsuite")
    nodes=[]
    for _ in range({"missing":0,"duplicate":2}.get(variant,1)):
        case=ET.SubElement(root,"testcase",classname=".".join(["tests",module,*classes]),name=instance)
        nodes.append("::".join(["tests/"+module+".py",*classes,instance]))
        if variant in ("failure","error","skipped"):
            ET.SubElement(case,variant).text="private"
    result=report.check_required(root,required)
    assert result["required"][0]["status"]==status
    assert result["passed"]==(status=="PASS") and "private" not in repr(result)
    assert report.missing_collected(nodes,required)==([module+"::"+name] if status=="MISSING" else [])
