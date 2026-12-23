"""Portable contracts only: does not execute Swift, Security or CryptoKit."""
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT / "ios"
PKG=IOS / "CourtPublicMonitor"
CORE=PKG / "Sources/CourtPublicMonitor"
UI=PKG / "Sources/CourtLocalRegistryUI/LocalRegistryView.swift"

class IOSLocalRegistryContracts(unittest.TestCase):
    def test_isolated_product_no_legacy_or_commercial_activation(self):
        manifest=(PKG / "Package.swift").read_text(encoding="utf-8")
        self.assertIn('name:"CourtLocalRegistryUI"',manifest)
        project=(IOS / "project.yml").read_text(encoding="utf-8")
        self.assertNotIn("CourtLocalRegistryUI",project)
        self.assertNotIn("CourtPublicMonitor",project)
        self.assertNotIn("CourtLocalRegistryView",(IOS / "CourtMobile/Sources/CourtMobileApp.swift").read_text(encoding="utf-8"))
        self.assertNotIn("CourtLocalRegistryView",(IOS / "CourtMobile/Sources/PersonalMobileViews.swift").read_text(encoding="utf-8"))

    def test_encrypted_codec_and_validated_confirmed_state(self):
        source=(CORE / "LocalRegistryState.swift").read_text(encoding="utf-8")
        for marker in ("manualEnabled=false","identity:nil,lastGood:nil","PublicCaseLinkRegistry()",
                       "MosgorsudPublicParser.canonical(safe) ?? safe","guard manualEnabled",
                       "entries[index].identity==nil","observation.identity==identity",
                       "observation.checkedAt >= $0.checkedAt","guard version==1",
                       "guard PublicCaseLink.canonical(entry.url)==entry.url",
                       "AES.GCM.seal","AES.GCM.open","authenticating:aad",
                       "try decoded.validate()","maxPlaintext=32*1024*1024"):
            self.assertIn(marker,source)
        for forbidden in ("UserDefaults","URLSession","FileManager","BGTaskScheduler"):
            self.assertNotIn(forbidden,source)

    def test_device_only_keychain_and_protected_atomic_file(self):
        source=(CORE / "LocalProtectedRegistryStore.swift").read_text(encoding="utf-8")
        for marker in ("#if os(iOS)","public static let shared","private init()",
                       'appendingPathComponent("CourtPublicMonitorLocal"',
                       'appendingPathComponent("registry.aesgcm"',
                       "kSecAttrSynchronizable as String:false",
                       "kSecAttrAccessibleWhenUnlockedThisDeviceOnly",
                       "SymmetricKey(size:.bits256)","SecItemCopyMatching","SecItemAdd",
                       "destinationOfSymbolicLink","isExcludedFromBackup=true",
                       "FileProtectionType.complete","values.isRegularFile==true",
                       "try LocalRegistryCodec.open(Data(contentsOf:file),key:key(create:false))",
                       "guard previous==expected","guard expected==LocalRegistryState()",
                       "ciphertext.write(to:file,options:[.atomic,.completeFileProtection])"):
            self.assertIn(marker,source)
        self.assertNotIn("UserDefaults",source)
        self.assertNotIn("removeItem",source)
        self.assertNotIn("URLSession",source)

    def test_explicit_ui_only_and_privacy(self):
        source=UI.read_text(encoding="utf-8")
        for marker in ("public struct CourtLocalRegistryView","@StateObject private var model",
                       "current.manualEnabled","Button {","model.beginCheck(value.url)",
                       "Добавление ссылок не отправляет запросы в суд.",
                       "Фоновая проверка выключена",
                       "Подтвердить это дело","model.confirm()",
                       "PublicCaseLink.canonical(value.url)==value.url",
                       'Link(destination:destination)',
                       "next.apply(result,for:entry.url)",
                       "store.save(next,replacing:previous)",
                       "model.cancelCheck()","Личные сведения скрыты",
                       "phase != .active"):
            self.assertIn(marker,source)
        self.assertIn(".task { await model.load() }",source)
        self.assertNotIn("BGTaskScheduler",source)
        self.assertNotRegex(source,r"\bStore\.shared\b")
        self.assertNotIn("Оплатить",source)
        self.assertNotIn("Подписка подтверждена",source)

    def test_multiple_actions_have_explicit_independent_button_styles(self):
        source=UI.read_text(encoding="utf-8")
        row=source.split("private func entry(",1)[1].split("public var body:",1)[0]
        link=row.split("Link(destination:destination)",1)[1].split("if MosgorsudPublicParser",1)[0]
        check=row.split("model.beginCheck(value.url)",1)[1].split("} else {",1)[0]
        remove=row.split('Button(role:.destructive) { removing=value.url',1)[1]
        self.assertIn(".buttonStyle(.borderless)",link)
        self.assertIn(".disabled(!model.available || phase != .active)",link)
        self.assertIn(".buttonStyle(.bordered)",check)
        self.assertIn(".disabled(!enabled || !model.available || phase != .active)",check)
        self.assertIn(".buttonStyle(.borderless)",remove)
        self.assertIn(".disabled(!model.available || phase != .active)",remove)
        self.assertIn("rather than one row-wide action",row)
        self.assertNotIn(".onTapGesture",row)

    def test_native_crypto_fixture_not_claimed_executed(self):
        source=(PKG / "Tests/CourtPublicMonitorTests/LocalRegistryStorageTests.swift").read_text(encoding="utf-8")
        for marker in ("testAESGCMRoundTripWrongKeyAndTamper","testUnknownVersionAndDuplicateEntriesFailValidation",
                       "testManualImportNoImplicitOptInAndAliasDedup","testSuccessfulOnlyAndFailedCheckPreservesState"):
            self.assertIn(marker,source)

if __name__=="__main__":
    unittest.main()
