"""Commercial QR camera source contracts; hardware and Swift not exercised."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios"

def read(name):
    return (IOS / name).read_text(encoding="utf-8")

class CommercialQRSourceTests(unittest.TestCase):
    def test_explicit_permission_and_manual_fallback(self):
        account=read("CourtMobile/Sources/PersonalMobileViews.swift").split("struct PersonalAccountView",1)[1]
        entry=account.split("private func openScanner()",1)[1].split("var body:some View",1)[0]
        for marker in ("reader.configured,!reader.loading,!cameraRequesting,phase == .active",
                       "AVCaptureDevice.authorizationStatus(for:.video)",
                       "case .authorized:", "case .notDetermined:", "case .denied:", "case .restricted:",
                       "@unknown default:", "AVCaptureDevice.requestAccess(for:.video)",
                       "Вставьте код с ПК вручную"):
            self.assertIn(marker,entry)
        self.assertEqual(entry.count("scanning=true"),1)
        self.assertIn("scanning=true",entry.split("case .authorized:",1)[1].split("case .notDetermined:",1)[0])
        self.assertNotIn("reader.pair",entry)
        self.assertIn("cameraRequesting=false",entry)
        self.assertIn("Button { openScanner() }",account)
        self.assertIn(".disabled(reader.loading || cameraRequesting)",account)
        self.assertIn('SecureField("Вставьте код с ПК"',account)

    def test_scanner_can_close_and_callback_is_gated(self):
        account=read("CourtMobile/Sources/PersonalMobileViews.swift").split("struct PersonalAccountView",1)[1]
        sheet=account.split(".sheet(isPresented:$scanning)",1)[1].split(".confirmationDialog",1)[0]
        self.assertIn("guard scanning,phase == .active,!reader.loading else { return }",sheet)
        self.assertIn('scanning=false; code=""; reader.pair(value)',sheet)
        self.assertIn('Button("Закрыть") { scanning=false }',sheet)
        self.assertIn('PersonalActionLabel(title:"Ввести код вручную"',sheet)
        self.assertIn(".privacySensitive()",sheet)
        self.assertNotIn(".ignoresSafeArea()",sheet)
        self.assertIn('if value != .active { code=""; scanning=false; disconnecting=false }',account)

    def test_serial_camera_lifecycle_and_qr_only(self):
        source=read("CourtMobile/Sources/Pickers.swift")
        commercial=source.split("#if COURTMON_PERSONAL_MOBILE",1)[1].split("#else",1)[0]
        self.assertIn("AVCaptureDevice.authorizationStatus(for:.video) == .authorized",commercial)
        self.assertIn("output.availableMetadataObjectTypes.contains(.qr)",commercial)
        self.assertIn("output.metadataObjectTypes=[.qr]",commercial)
        self.assertIn("object.type == .qr",commercial)
        self.assertIn("guard visible,!done",commercial)
        self.assertIn("private let sessionQueue=DispatchQueue",commercial)
        self.assertEqual(commercial.count("sessionQueue.async"),2)
        self.assertEqual(commercial.count("session.startRunning()"),1)
        self.assertEqual(commercial.count("session.stopRunning()"),1)
        self.assertNotIn("DispatchQueue.global",commercial)
        self.assertIn("static func dismantleUIViewController",commercial)
        self.assertIn("override func viewWillDisappear",commercial)
        self.assertIn("preview?.frame=view.bounds",commercial)
        self.assertIn("label.adjustsFontForContentSizeCategory=true",commercial)
        for marker in ("AVCapturePhotoOutput","AVCaptureMovieFileOutput","AVMediaType.audio","PHPhotoLibrary"):
            self.assertNotIn(marker,commercial)

    def test_no_extra_camera_capabilities_or_links(self):
        target=read("project.yml").split("  CourtMobileCommercial:",1)[1].split("schemes:",1)[0]
        self.assertIn("NSCameraUsageDescription:",target)
        self.assertNotIn("NSMicrophoneUsageDescription:",target)
        self.assertNotIn("NSPhotoLibraryUsageDescription:",target)
        self.assertNotIn("UIBackgroundModes",target)
        client=read("CourtMobile/Sources/PersonalMobileClient.swift")
        self.assertIn("PersonalReaderPair(code:text,trustedOrigin:origin)",client)
        self.assertIn("Persist only after the server and authenticated snapshot agree.",client)

    def test_no_fabricated_hearing_types_from_snapshot(self):
        core=read("CourtCore/Sources/CourtCore/PersonalReader.swift")
        record=core.split("public struct PersonalReaderCase:",1)[1].split("}",1)[0]
        self.assertEqual(record.count("public let "),4)
        for key in ("number","court_name","instance","next_hearing"):
            self.assertIn(f"public let {key}: String",record)
        self.assertNotIn("event_type",record)

if __name__ == "__main__":
    unittest.main()
