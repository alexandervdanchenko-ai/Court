"""Offline acceptance runner contracts; no Xcode command is executed."""
import importlib.util
import json
import plistlib
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]
TOOLS=ROOT/"ios/tools"
MANIFEST=TOOLS/"safe_ios_draft_manifest.json"
spec=importlib.util.spec_from_file_location("safe_ios_check",TOOLS/"check_safe_ios_draft.py")
checker=importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def test_locked_source_staging_and_no_unreviewed_files(tmp_path):
    expected=checker.load(MANIFEST)
    assert expected["source_commit"]=="243eae38adc470c96e8ba3aa75f78b9eab78792c"
    assert expected["source_tree"]=="6b51ac6f9ef1bef9aabffd5e213b6f3af20313fa"
    assert len(expected["files"])==24
    stage=tmp_path/"stage"
    checker.prepare(ROOT,MANIFEST,stage)
    assert {p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()}==set(expected["files"])
    bad=tmp_path/"bad.json"
    first=next(iter(expected["files"]))
    expected["files"][first]="0"*40
    bad.write_text(json.dumps(expected))
    with pytest.raises(ValueError,match="source hash mismatch"):
        checker.prepare(ROOT,bad,tmp_path/"bad-stage")
    assert not (tmp_path/"bad-stage").exists()


def test_graph_and_compiler_membership_fail_closed(tmp_path):
    manifest=checker.load(MANIFEST)
    stage=tmp_path/"stage"
    checker.prepare(ROOT,MANIFEST,stage)
    public={"name":"CourtPublicCore","path":str(stage/"ios/CourtPublicCore"),"dependencies":[]}
    lan={"name":"PersonalLanWireDraft","path":str(stage/"ios/drafts/PersonalLanWire"),"dependencies":[public]}
    graph=tmp_path/"graph.json";graph.write_text(json.dumps(lan))
    checker.check_graph(MANIFEST,stage,"PersonalLanWireDraft",graph)
    lan["dependencies"].append({"name":"CourtCore","path":"unexpected","dependencies":[]})
    graph.write_text(json.dumps(lan))
    with pytest.raises(ValueError,match="unexpected dependency graph"):
        checker.check_graph(MANIFEST,stage,"PersonalLanWireDraft",graph)
    derived=tmp_path/"derived";derived.mkdir()
    listing=derived/"Editor.SwiftFileList"
    sources=manifest["compile"]["editor"]["sources"]
    listing.write_text("\n".join(str(stage/p) for p in sources))
    checker.check_compiled(MANIFEST,stage,derived,"editor")
    listing.write_text(str(stage/sources[0]))
    with pytest.raises(ValueError,match="compiler membership"):
        checker.check_compiled(MANIFEST,stage,derived,"editor")

    validation=tmp_path/"validation-derived";validation.mkdir()
    listing=validation/"Validation.SwiftFileList"
    sources=manifest["compile"]["validation"]["sources"]
    local="ios/drafts/PersonalLanValidation/LocalManualLinksView.swift"
    assert local in sources and len(sources)==8
    listing.write_text("\n".join(str(stage/p) for p in sources))
    (validation/"Validation.LinkFileList").write_text("synthetic reviewed object list")
    checker.check_compiled(MANIFEST,stage,validation,"validation")
    listing.write_text("\n".join(str(stage/p) for p in sources if p!=local))
    with pytest.raises(ValueError,match="compiler membership"):
        checker.check_compiled(MANIFEST,stage,validation,"validation")


def test_plist_and_settings_gate_rejects_broad_access(tmp_path):
    app=tmp_path/"CourtMobileWireValidation.app";app.mkdir()
    (app/"CourtMobileWireValidation").write_bytes(b"synthetic placeholder, never executed")
    info={"CFBundleIdentifier":"ru.danchenko.courtmonitor.wirevalidation",
          "CFBundleSupportedPlatforms":["iPhoneSimulator"],
          "NSAppTransportSecurity":{"NSAllowsArbitraryLoads":False}}
    with (app/"Info.plist").open("wb") as file: plistlib.dump(info,file)
    checker.check_plist(app)
    info["NSCalendarsUsageDescription"]="synthetic unwanted permission"
    with (app/"Info.plist").open("wb") as file: plistlib.dump(info,file)
    with pytest.raises(ValueError,match="unexpected permission"):
        checker.check_plist(app)
    settings={"PLATFORM_NAME":"iphonesimulator","SUPPORTED_PLATFORMS":"iphonesimulator",
              "CODE_SIGNING_ALLOWED":"NO","CODE_SIGNING_REQUIRED":"NO"}
    f=tmp_path/"settings.json"
    f.write_text(json.dumps([{"target":"PersonalNoteCalendarEditorDraft","buildSettings":settings}]))
    checker.check_settings(f,"PersonalNoteCalendarEditorDraft")
    settings["CODE_SIGN_ENTITLEMENTS"]="unexpected.entitlements"
    f.write_text(json.dumps([{"target":"PersonalNoteCalendarEditorDraft","buildSettings":settings}]))
    with pytest.raises(ValueError,match="unexpected signing"):
        checker.check_settings(f,"PersonalNoteCalendarEditorDraft")


def test_editor_symbol_gate_detects_empty_conditional(tmp_path):
    log=tmp_path/"symbols.log"
    log.write_text("synthetic: PersonalNoteCalendarEditorDraft.PersonalNoteCalendarEditor.present(from:")
    checker.check_editor_symbols(log)
    log.write_text("synthetic: empty conditional")
    with pytest.raises(ValueError,match="entry symbol missing"):
        checker.check_editor_symbols(log)


def test_runner_explicit_safe_compile_only_scope():
    source=(TOOLS/"validate_safe_ios_draft.sh").read_text()
    assert '--compile-only' in source and '!= Darwin' in source
    assert source.count("swift test --package-path")==3
    assert "graph PersonalNoteCalendarEditorDraft" in source
    assert "generic/platform=iOS Simulator" in source
    assert "-sdk iphonesimulator" in source
    assert "CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO" in source
    assert "SUPPORTED_PLATFORMS=iphonesimulator" in source
    assert "-disableAutomaticPackageResolution -skipPackageUpdates" in source
    assert '-project CourtMobileWireValidation.xcodeproj -scheme CourtMobileWireValidation' in source
    assert '-workspace . -scheme PersonalNoteCalendarEditorDraft' in source
    assert 'python3 "$checker" compiled' in source and 'python3 "$checker" plist' in source
    assert 'xcrun nm "$object" | xcrun swift-demangle' in source
    assert 'python3 "$checker" editor-symbols' in source
    commands="\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    for forbidden in ("-sdk iphoneos","generic/platform=iOS'","simctl","xcodebuild archive","xcodebuild -exportArchive",
                      "swift run","xcodebuild test","xcodebuild -allowProvisioningUpdates","brew install","curl ","git fetch","open "):
        assert forbidden not in commands
