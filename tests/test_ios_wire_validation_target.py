"""Portable XcodeGen/Info.plist membership checks, not native compilation."""
import json
import plistlib
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/"ios"
TARGET=IOS/"drafts/PersonalLanValidation"
NAME="CourtMobileWireValidation"

def test_isolated_target_exact_source_and_package_graph():
    spec=json.loads((TARGET/"project.json").read_text())
    assert set(spec)=={"name","options","packages","targets","schemes"}
    assert spec["name"]==NAME and set(spec["targets"])=={NAME}
    assert spec["packages"]=={"PersonalLanWireDraft":{"path":"../PersonalLanWire"},"CourtPublicCore":{"path":"../../CourtPublicCore"}}
    target=spec["targets"][NAME]
    assert set(target)=={"type","platform","sources","dependencies","settings"}
    assert target["type"]=="application" and target["platform"]=="iOS"
    assert target["sources"]==[{"path":"ValidationApp.swift"},{"path":"PublicCaseDetailView.swift"},{"path":"LocalManualLinksView.swift"}]
    assert target["dependencies"]==[{"package":"PersonalLanWireDraft","product":"PersonalLanWireDraft"},{"package":"CourtPublicCore","product":"CourtPublicCore"}]
    assert {p.name for p in TARGET.glob("*.swift")}=={"ValidationApp.swift","PublicCaseDetailView.swift","LocalManualLinksView.swift"}
    draft=(TARGET/"../PersonalLanWire/Package.swift").read_text()
    shared=(IOS/"CourtPublicCore/Package.swift").read_text()
    assert '.package(path: "../../CourtPublicCore")' in draft
    assert '.package(path: "../../CourtCore")' not in draft
    assert 'sources: ["EphemeralLanWire.swift", "EphemeralLanPublicCardPresentation.swift", "EphemeralLanRequestFlow.swift"]' in draft
    assert 'sources: ["PublicCaseLink.swift", "CourtPublicHearingDate.swift"]' in shared
    assert 'dependencies:' not in shared.split('targets: [',1)[0]
    assert NAME not in (IOS/"project.yml").read_text()
    assert spec["schemes"]=={NAME:{"build":{"targets":{NAME:["running"]}}}}

def test_unsigned_simulator_only_identity_and_strict_plist():
    spec=json.loads((TARGET/"project.json").read_text())
    settings=spec["targets"][NAME]["settings"]["base"]
    assert settings["PRODUCT_BUNDLE_IDENTIFIER"]=="ru.danchenko.courtmonitor.wirevalidation"
    assert settings["SUPPORTED_PLATFORMS"]=="iphonesimulator"
    assert settings["SDKROOT"]=="iphonesimulator"
    assert settings["CODE_SIGNING_ALLOWED"]=="NO"
    assert settings["CODE_SIGNING_REQUIRED"]=="NO"
    assert settings["CODE_SIGN_IDENTITY"]==""
    assert settings["SKIP_INSTALL"]=="YES"
    assert settings["GENERATE_INFOPLIST_FILE"]=="NO"
    assert settings["INFOPLIST_FILE"]=="Validation-Info.plist"
    assert "CODE_SIGN_ENTITLEMENTS" not in settings
    assert not list(TARGET.rglob("*.entitlements"))
    with (TARGET/"Validation-Info.plist").open("rb") as file:
        info=plistlib.load(file)
    assert info["NSAppTransportSecurity"]=={"NSAllowsArbitraryLoads":False}
    assert set(info)=={"CFBundleDevelopmentRegion","CFBundleDisplayName","CFBundleExecutable","CFBundleIdentifier","CFBundleInfoDictionaryVersion","CFBundleName","CFBundlePackageType","CFBundleShortVersionString","CFBundleVersion","LSRequiresIPhoneOS","UILaunchScreen","UISupportedInterfaceOrientations","NSAppTransportSecurity"}

def test_harness_has_no_runtime_integration_or_real_records():
    source=(TARGET/"ValidationApp.swift").read_text()
    assert {line for line in source.splitlines() if line.startswith("import ")}=={"import SwiftUI","import PersonalLanWireDraft"}
    for marker in ("EphemeralLanInvite.self","EphemeralLanSession.self","EphemeralLanPublicCardPresentation.self","No connection, account, real case data or payment."):
        assert marker in source
    for forbidden in ("URLSession","URLRequest","SecTrust","NWConnection","Store.shared","PhoneMonitor","UserDefaults","FileManager","Keychain","StoreKit","openURL(",".task","onAppear","EphemeralLanInvite(","http://","https://"):
        assert forbidden not in source
    assert {p.relative_to(TARGET).as_posix() for p in TARGET.rglob("*.json")}=={"project.json"}


def test_case_detail_only_sanitized_typed_card_and_passive_presentation():
    source=(TARGET/"PublicCaseDetailView.swift").read_text(encoding="utf-8")
    assert {line for line in source.splitlines() if line.startswith("import ")}=={"import SwiftUI","import PersonalLanWireDraft"}
    renderer=source.split("struct PublicCaseDetailView: View",1)[1].split("struct SyntheticPublicCardPreview:",1)[0]
    assert "private let presentation:EphemeralLanPublicCardPresentation?" in renderer
    assert "if phase == .active,let card=presentation" in renderer
    assert "PublicCardContent(fields:PublicCardFields(card))" in renderer
    assert ".privacySensitive()" in renderer
    for marker in ("card.number","card.court","card.instance","card.eventType","card.hearingDate","card.hearingTime","card.room","card.plaintiffs","card.defendants","card.plaintiffsPlaceholder","card.defendantsPlaceholder","card.participantsNote","card.scheduleNote","card.officialURL?.absoluteString"):
        assert marker in source
    assert "ForEach(names.indices" in source and "Text(verbatim:names[index])" in source
    assert 'fields.officialURL ?? "Ссылка не передана"' in source
    assert "Text(verbatim:value)" in source
    for forbidden in ("@State","@StateObject","@ObservedObject","URLSession","URLRequest","openURL(","Link(destination:","Button(","NavigationLink","Store.shared","PhoneMonitor","UserDefaults","FileManager","Keychain","StoreKit","EphemeralLanInvite(",".task","onAppear","Date()"):
        assert forbidden not in source
    assert "Учебный пример · не реальные судебные сведения" in source
    assert "PublicCardContent(fields:.synthetic)" in source
    app=(TARGET/"ValidationApp.swift").read_text(encoding="utf-8")
    assert "SyntheticPublicCardPreview()" in app
    assert "PublicCaseDetailView(" not in app

def test_local_manual_links_view_only_explicit_local_flow_and_no_activation():
    source=(TARGET/"LocalManualLinksView.swift").read_text(encoding="utf-8")
    app=(TARGET/"ValidationApp.swift").read_text(encoding="utf-8")
    core=(IOS/"CourtPublicCore/Sources/CourtPublicCore/PublicCaseLink.swift").read_text(encoding="utf-8")
    suite=(IOS/"CourtPublicCore/Tests/CourtPublicCoreTests/PublicHelpersTests.swift").read_text(encoding="utf-8")
    assert {line for line in source.splitlines() if line.startswith("import ")}=={"import SwiftUI","import CourtPublicCore"}
    assert "LocalManualLinksView(" not in app
    assert "LocalManualLinkListFlow()" in source and "TextEditor(text:$input)" in source
    assert "flow.prepare(input)\n                                input=\"\"" in source
    assert "_=flow.confirm()" in source and ".disabled(preview.additions.isEmpty)" in source
    assert "flow.cancel()" in source and ".onDisappear { clearDraft() }" in source
    assert "if next != .active { clearDraft() }" in source and "if phase == .active" in source
    assert "preview.report.added" in source and "preview.report.duplicates" in source and "preview.report.rejected" in source
    assert "Text(verbatim:link)" in source and "ForEach(flow.links,id:" in source
    assert "Сайт суда не проверялся, синхронизации с компьютером нет." in source
    flow=core.split("public struct LocalManualLinkListFlow:",1)[1]
    assert "private var registry=PublicCaseLinkRegistry()" in flow
    assert "pending=registry.previewManualImport(pasted)" in flow
    assert "pending=nil\n        return registry.commitManualImport(preview,confirmed:true)" in flow
    assert "public mutating func cancel()" in flow
    assert "testLocalManualLinkListFlowPreviewCancelAndExplicitConfirm" in suite
    assert "XCTAssertNil(flow.confirm())" in suite and "XCTAssertEqual(preview.report.rejected,1)" in suite
    for forbidden in ("URLSession","URLRequest","openURL(","Link(destination:","NavigationLink","UIPasteboard","UserDefaults","FileManager","Keychain","StoreKit","EphemeralLan","Task {","print("):
        assert forbidden not in source and forbidden not in flow
