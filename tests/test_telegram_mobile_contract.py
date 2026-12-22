"""Source-contract мобильного Telegram-среза; не заменяет Swift build/XCTest на macOS."""
import json
import re
import uuid
from pathlib import Path

from courtmon import telegram_sync as ts

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "ios" / "CourtCore"
SOURCES = CORE / "Sources" / "CourtCore"
TESTS = CORE / "Tests" / "CourtCoreTests"
MOBILE = (SOURCES / "TelegramMobile.swift").read_text(encoding="utf-8")
TDLIB = (SOURCES / "TelegramTDLib.swift").read_text(encoding="utf-8")
XCTEST = (TESTS / "TelegramMobileTests.swift").read_text(encoding="utf-8")


def test_mobile_sources_are_in_core_and_xctest_targets_without_side_dependencies():
    package = (CORE / "Package.swift").read_text(encoding="utf-8")
    project = (ROOT / "ios" / "project.yml").read_text(encoding="utf-8")
    assert '.target(name: "CourtCore")' in package
    assert '.testTarget(name: "CourtCoreTests", dependencies: ["CourtCore"]' in package
    assert "path: CourtCore" in project and "path: CourtMobile/Sources" in project
    # SwiftPM/XcodeGen включают новые .swift автоматически; внешнего package dependency пока нет.
    assert ".package(url:" not in package
    for name in ("TelegramMobile.swift", "TelegramTDLib.swift"):
        assert (SOURCES / name).is_file()
    assert (TESTS / "TelegramMobileTests.swift").is_file()


def test_tdlib_adapter_uses_current_document_schema_and_final_delivery_ack():
    for marker in (
        '"@type": "inputMessageDocument"', '"@type": "inputDocument"',
        '"@type": "inputFileLocal"', '"@type": "messageSendOptions"',
        '"updateMessageSendSucceeded"', '"updateMessageSendFailed"',
        '"chatTypePrivate"', '"messageSenderUser"', '"downloadFile"',
        '"synchronous": true', "func nextUpdate() async throws -> Data",
    ):
        assert marker in TDLIB
    # Первичный ответ sendMessage лишь даёт temporary message id; затем обязателен update loop.
    send = TDLIB.index('request("sendMessage"')
    message_id = TDLIB.index("sentMessageID", send)
    wait = TDLIB.index("while true", message_id)
    final = TDLIB.index("TDLibUpdateCodec.delivery", wait)
    assert send < message_id < wait < final
    assert "sendMessage(chatID:" not in TDLIB  # нет ложного второго Bot API transport
    assert "URLSession" not in TDLIB


def test_persistent_mobile_staging_checkpoint_pacing_and_secret_scrubbing_contracts():
    telegram = (SOURCES / "Telegram.swift").read_text(encoding="utf-8")
    for marker in (
        "public final class TelegramIncomingStore", "public actor TelegramSendState",
        "public func addPart", "public func addManifest", "public func consume",
        "public func pendingTransfers", "public func cleanup",
        "FileProtectionType.completeUntilFirstUserAuthentication", "options: [.atomic]",
        "SHA256.hash(data: result)", "TelegramLimits.retention * 30",
        "current.nextDocument == current.documentCount",
    ):
        assert marker in MOBILE
    assert "historyFile: URL" in telegram
    assert "try persistHistory()" in telegram
    # Адаптер не журналирует server message/ciphertext и не подставляет их в localizedDescription.
    for forbidden in ("print(", "NSLog", "os_log", "localizedDescription", "try!"):
        assert forbidden not in MOBILE
        assert forbidden not in TDLIB
    assert "TDLib запрещает показывать/обрабатывать message при коде 406" in TDLIB
    assert 'if code == 406' in TDLIB
    assert 'error["message"]' not in TDLIB.split("enum TDLibErrorMapper")[0]


def test_python_and_swift_share_document_names_and_mobile_xctest_scenarios():
    transfer_id = str(uuid.uuid4()).upper()
    item = ts.make_transfer("snapshot", "pc-node", str(uuid.uuid4()), b"encrypted", transfer_id)
    manifest_name, manifest_data = item.document(0)
    part_name, payload = item.document(1)
    canonical = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    assert re.fullmatch(rf"courtmon-{canonical}\.json", manifest_name)
    assert re.fullmatch(rf"courtmon-{canonical}-0001\.bin", part_name)
    assert payload == b"encrypted"
    assert set(json.loads(manifest_data)) == {"v", "kind", "node_id", "upload_id", "size", "sha256", "parts"}
    for scenario in (
        "testIncomingStoreRestoresOutOfOrderPartAndConsumesOnlyOnce",
        "testIncomingStoreRejectsConflictAndExpiresRejectedSet",
        "testSendStateAndPacerRestoreTheirPersistentPositions",
        "testTDLibSendUsesInputDocumentAndWaitsForFinalSuccess",
        "testTDLibReceivesOnlyBoundPrivateOwnerAndPersistsBothDocuments",
        "testTDLibFailureKeepsRetryAfterAndDoesNotLeakServerMessage",
    ):
        assert f"func {scenario}()" in XCTEST
