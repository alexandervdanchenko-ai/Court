"""Source-contract нативного TDLib/Store среза; НЕ заменяет Swift build, XCTest и приёмку на iPhone."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "ios" / "CourtCore"
SOURCES = CORE / "Sources" / "CourtCore"
XCTESTS = CORE / "Tests" / "CourtCoreTests"
MOBILE = ROOT / "ios" / "CourtMobile" / "Sources"
NATIVE = (SOURCES / "TelegramNative.swift").read_text(encoding="utf-8")
NATIVE_TESTS = (XCTESTS / "TelegramNativeTests.swift").read_text(encoding="utf-8")
STORE = (MOBILE / "Store.swift").read_text(encoding="utf-8")
RUNTIME = (MOBILE / "Store+Telegram.swift").read_text(encoding="utf-8")
UI = (MOBILE / "TelegramSetupView.swift").read_text(encoding="utf-8")


def test_native_sources_and_xctests_are_in_automatic_targets_without_fake_binary_dependency():
    package = (CORE / "Package.swift").read_text(encoding="utf-8")
    project = (ROOT / "ios" / "project.yml").read_text(encoding="utf-8")
    assert '.target(name: "CourtCore")' in package
    assert '.testTarget(name: "CourtCoreTests", dependencies: ["CourtCore"]' in package
    assert "path: CourtCore" in project and "path: CourtMobile/Sources" in project
    assert (SOURCES / "TelegramNative.swift").is_file()
    assert (XCTESTS / "TelegramNativeTests.swift").is_file()
    assert (MOBILE / "Store+Telegram.swift").is_file()
    # Framework должен быть встроен и подписан на этапе Xcode-сборки; здесь не выдумываем binary target.
    assert ".binaryTarget" not in package
    assert ".package(url:" not in package
    assert "URLSession" not in NATIVE
    assert not re.search(r"https?://", NATIVE)


def test_current_c_abi_response_routing_cancellation_and_closed_unload_contract():
    for marker in (
        '"td_create_client_id"', '"td_send"', '"td_receive"',
        "public static func bundled()", "dlopen", "dlsym",
        "private static let receiveGate", "pending: [String: CheckedContinuation<Data, Error>]",
        "private var updateWaiters", "withTaskCancellationHandler", "Task.isCancelled",
        '"@type": "close"', "waitForTermination()", "authorizationStateClosed",
        "if safeToUnload { api.unload() }",
    ):
        assert marker in NATIVE
    assert '"td_json_client_create"' not in NATIVE
    close = NATIVE.index("public func close()")
    wait = NATIVE.index("try await waitForTermination()", close)
    assert close < wait
    assert NATIVE.index("terminated = true") < NATIVE.index("failAll(TelegramTransportError(.cancelled")


def test_tdlib_authorization_configuration_and_xctest_flows_are_present():
    for marker in (
        "public actor TDLibAuthenticator", '"getAuthorizationState"',
        '"setTdlibParameters"', '"setAuthenticationPhoneNumber"',
        '"checkAuthenticationCode"', '"checkAuthenticationPassword"',
        '"createPrivateChat"', "openPrivateChat(peerUserID: Int64)",
        '"database_encryption_key": configuration.databaseEncryptionKey.base64EncodedString()',
        '"use_test_dc": false', '"use_secret_chats": false',
        'objectType.hasPrefix("authorizationState")',
    ):
        assert marker in NATIVE
    assert '"updateConnectionState"' in NATIVE_TESTS
    for scenario in (
        "testAuthorizationPhoneCodePasswordAndBoundBotChat",
        "testRestoredReadySessionDoesNotAskForPhoneAgain",
        "testUnsupportedRegistrationStopsWithoutInventingCredentials",
        "testAuthorizationErrorDoesNotLeakServerMessageOrPassword",
        "testTelegramOnlyPairContainsPublicBotIDButNeverToken",
        "testNativeConnectionSeparatesResponseAndUpdateAndClosesSafely",
    ):
        assert f"func {scenario}()" in NATIVE_TESTS
    # Синхронный autoclosure XCTAssertEqual не должен получать async-вызов.
    assert not re.search(r"XCTAssert(?:Equal|True|False|Nil|NotNil)\(try await", NATIVE_TESTS)
    assert "private password ciphertext" in NATIVE_TESTS  # mock-секрет используется только для проверки scrubbing
    assert 'XCTAssertFalse(diagnostic.contains("private-password"))' in NATIVE_TESTS


def test_keychain_secret_boundary_and_public_bot_binding_contract():
    for account in ("telegram.api_id", "telegram.api_hash", "telegram.database_key", "telegram.key"):
        assert f'Keychain.save("{account}"' in RUNTIME or f'Keychain.delete("{account}"' in RUNTIME
    assert 'defaults.set(String(botUserID), forKey: "telegram.bot_id")' in RUNTIME
    assert "SymmetricKey(size: .bits256)" in RUNTIME
    assert "Data(base64Encoded: encodedKey)" in RUNTIME
    assert "openPrivateChat(peerUserID: botUserID)" in RUNTIME
    assert "ownerUserID: botUserID" in RUNTIME
    for forbidden in (
        'defaults.set(apiHash', 'defaults.set(phone', 'defaults.set(code', 'defaults.set(password',
        'UserDefaults.standard.set(apiHash', 'TextField("chat_id"', 'TextField("Chat ID"',
    ):
        assert forbidden not in RUNTIME + UI
    assert "TelegramSetupSection()" in (MOBILE / "SetupView.swift").read_text(encoding="utf-8")
    assert "TelegramSetupSection()" in (MOBILE / "OtherViews.swift").read_text(encoding="utf-8")
    assert 'SecureField("Telegram API hash"' in UI
    assert 'SecureField("Пароль двухэтапной аутентификации"' in UI


def test_store_persistent_send_checkpoint_and_no_relay_cursor_mixing_contract():
    for marker in (
        "case telegram", "case .telegram:", "func sendAllTelegram()",
        "TelegramSendState(file:", "TelegramPacer(historyFile:",
        "TelegramSender(transport: adapter", "state.prepare(packet: packet)",
        "state.acknowledge(", "state.finish(packetID: packet.id)",
        "outbox.acknowledge(packetID: packet.id, nextCursor: packet.baseSeq)",
        "telegramRetryNotBefore", "relayTelegramFailures < 2",
        "Self.blocksRelayFallback(relayError)", "Self.safeTelegramError(telegramError)",
    ):
        assert marker in STORE + RUNTIME
    send = RUNTIME.index("func sendAllTelegram()")
    prepare = RUNTIME.index("state.prepare(packet: packet)", send)
    acknowledge = RUNTIME.index("state.acknowledge(", prepare)
    outbox_ack = RUNTIME.index("outbox.acknowledge(packetID: packet.id, nextCursor: packet.baseSeq)", acknowledge)
    finish = RUNTIME.index("state.finish(packetID: packet.id)", outbox_ack)
    assert prepare < acknowledge < outbox_ack < finish
    assert "nextCursor: packet.baseSeq" in RUNTIME
    assert "guard !licenseLocked" in RUNTIME


def test_receive_snapshot_policy_and_reset_serialization_contract():
    for marker in (
        "adapter.receiveOnce()", "await pauseTelegramReceiveLoop()",
        "readTelegramSnapshots(staging:", "manifest.kind == .snapshot",
        "decodeMobileSnapshot(payload, key: key)", "candidate.snapshot.v == 2",
        "RelaySnapshotPolicy.stamp(", "candidate.channel = .telegram",
        "telegramReloadPending", "clearTelegramOnReset()",
        "await previous.value", "try await connection.close()",
        "telegramCleanupTask", "receive.cancel()",
    ):
        assert marker in STORE + RUNTIME
    assert "manifest.kind == .journal" not in RUNTIME
    assert "manifest.kind == .command" not in RUNTIME
    # Новые исходники не печатают секреты/ошибки сервера и не используют force-try.
    for source in (NATIVE, RUNTIME, UI):
        assert "print(" not in source
        assert "NSLog" not in source
        assert "try!" not in source
    assert "localizedDescription" not in RUNTIME


def test_macos_ci_builds_and_tests_working_branches_without_publishing_releases():
    workflow = (ROOT / ".github" / "workflows" / "ios.yml").read_text(encoding="utf-8")
    assert 'branches: [main, develop/commercial, "feature/k4-*"]' in workflow
    assert "cd ios/CourtCore && swift test" in workflow
    assert "brew install xcodegen" in workflow
    assert "xcodebuild -project CourtMobile.xcodeproj" in workflow
    assert "CODE_SIGNING_ALLOWED=NO" in workflow
    assert "build > ../xcodebuild.log 2>&1 || true" not in workflow
    assert workflow.count("if: success() && github.ref == 'refs/heads/main'") >= 2
    assert "if: failure() && github.ref == 'refs/heads/main'" in workflow
    assert "if: github.ref == 'refs/heads/main'" in workflow
    assert "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02" in workflow
