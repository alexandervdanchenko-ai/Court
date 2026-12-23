"""Контракт исходников Android; не заменяет Gradle, JVM-тесты, lint и приёмку на устройстве."""
import hashlib
import json
from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parent.parent
ANDROID = ROOT / "android"
CORE = ANDROID / "core" / "src" / "main" / "kotlin" / "ru" / "danchenko" / "courtmonitor" / "core"
APP = ANDROID / "app" / "src" / "main" / "java" / "ru" / "danchenko" / "courtmonitor"


def test_android_project_pins_supported_toolchain_and_real_package():
    catalog = tomllib.loads((ANDROID / "gradle" / "libs.versions.toml").read_text(encoding="utf-8"))
    versions = catalog["versions"]
    assert versions["agp"] == "8.13.2"
    assert versions["compileSdk"] == "36"
    assert versions["targetSdk"] == "36"
    assert versions["minSdk"] == "26"
    wrapper = (ANDROID / "gradle" / "wrapper" / "gradle-wrapper.properties").read_text(encoding="utf-8")
    assert "gradle-8.13-bin.zip" in wrapper
    assert "distributionSha256Sum=20f1b1176237254a6fc204d8434196fa11a4cfb387567519c61556e8710aed78" in wrapper
    jar = (ANDROID / "gradle" / "wrapper" / "gradle-wrapper.jar").read_bytes()
    assert hashlib.sha256(jar).hexdigest() == "81a82aaea5abcc8ff68b3dfcb58b3c3c429378efd98e7433460610fecd7ae45f"
    app = (ANDROID / "app" / "build.gradle.kts").read_text(encoding="utf-8")
    assert 'applicationId = "ru.danchenko.courtmonitor"' in app
    assert "VERSION_17" in app and 'jvmTarget.set(JvmTarget.JVM_17)' in app


def test_android_core_uses_shared_crypto_format_and_bounds_inflate():
    crypto = (CORE / "SyncCrypto.kt").read_text(encoding="utf-8")
    for marker in (
        'Cipher.getInstance("AES/GCM/NoPadding")', "GCMParameterSpec(TAG_BITS", "private const val NONCE_BYTES = 12",
        "private const val TAG_BYTES = 16", "Inflater(true)", "MAX_PLAINTEXT_BYTES", "inflater.remaining != 0",
        "Base64.getUrlDecoder()", "Base64.getEncoder().encodeToString(bytes) != text",
    ):
        assert marker in crypto
    assert "trustAll" not in crypto and "HostnameVerifier" not in crypto
    for source in CORE.glob("*.kt"):
        text = source.read_text(encoding="utf-8")
        assert "println(" not in text and "print(" not in text


def test_android_pairing_and_anti_rollback_have_shared_fixture_tests():
    pair = (CORE / "PairInfo.kt").read_text(encoding="utf-8")
    policy = (CORE / "SnapshotPolicy.kt").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))
    for marker in ("values.put(name", "validHttpsUrl", "validOneTimeCode", "validSpkiPin", "validTelegramUserId"):
        assert marker in pair
    assert "snapshot.node != envelopeNode" in policy
    assert "candidate.sequence > (highWater ?: 0)" in policy
    assert "snapshot.relayPeers" in policy
    assert "Fixtures.shared" in tests and "Fixtures.legacy" in tests
    assert "tampering" in tests and "trailing data" in tests


def test_android_ci_builds_tests_and_uploads_debug_apk_without_release_permissions():
    workflow = (ROOT / ".github" / "workflows" / "android.yml").read_text(encoding="utf-8")
    assert "contents: read" in workflow and "contents: write" not in workflow
    assert "actions/setup-java@cf277c60eb25467037889841efdb72551f06f6c3" in workflow
    assert ':core:test :app:assembleDebug :app:lintDebug' in workflow
    assert 'platforms;android-36' in workflow and 'build-tools;36.0.0' in workflow
    assert "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02" in workflow
    assert "gh release" not in workflow and "gh issue" not in workflow


def test_android_launcher_binds_real_activation_without_unneeded_sensitive_permissions():
    manifest = (ANDROID / "app" / "src" / "main" / "AndroidManifest.xml").read_text(encoding="utf-8")
    activity = (ANDROID / "app" / "src" / "main" / "java" / "ru" / "danchenko" / "courtmonitor" / "MainActivity.kt").read_text(encoding="utf-8")
    assert 'android:allowBackup="false"' in manifest
    assert 'android:usesCleartextTraffic="false"' in manifest
    assert '<uses-permission android:name="android.permission.INTERNET" />' in manifest
    assert "android.permission.CAMERA" not in manifest
    assert "Button(" in activity and "setOnClickListener" in activity
    assert "flow.activate(pair)" in activity and "flow::refresh" in activity and "store::reset" in activity
    assert "WindowInsetsCompat.Type.systemBars()" in activity


def test_android_pairing_uses_keystore_atomic_encryption_and_real_device_tests():
    state = (CORE / "PairingState.kt").read_text(encoding="utf-8")
    store = (CORE / "PairingStore.kt").read_text(encoding="utf-8")
    cipher = (APP / "AndroidKeystorePairingCipher.kt").read_text(encoding="utf-8")
    android_store = (APP / "AndroidPairingStore.kt").read_text(encoding="utf-8")
    instrumented = (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    instrumented_source = "\n".join(path.read_text(encoding="utf-8") for path in instrumented)
    workflow = (ROOT / ".github" / "workflows" / "android.yml").read_text(encoding="utf-8")

    assert 'KeyStore.getInstance(PROVIDER)' in cipher and 'PROVIDER = "AndroidKeyStore"' in cipher
    for marker in (
        "KeyProperties.KEY_ALGORITHM_AES", ".setKeySize(256)", "KeyProperties.BLOCK_MODE_GCM",
        ".setRandomizedEncryptionRequired(true)", ".setUserAuthenticationRequired(false)",
        'Cipher.getInstance(TRANSFORMATION)', "GCMParameterSpec(TAG_BITS",
    ):
        assert marker in cipher
    assert "setIsStrongBoxBacked" not in cipher and "setUnlockedDeviceRequired" not in cipher
    assert "noBackupFilesDir" in android_store and "AtomicFile" in android_store
    for marker in ("startWrite()", "finishWrite(stream)", "failWrite(stream)"):
        assert marker in android_store
    assert "SharedPreferences" not in state + store + cipher + android_store
    assert "oneTimeCode" not in state and "PairingStateData" in state
    assert "readState() ?: PairingState.fresh()" in store
    assert "PairingState.fresh().also(::writeState)" in store
    for test_name in (
        "realKeystorePersistsEncryptedPairingAcrossInstances", "wrongKeyAndTamperingFailClosed",
        "resetKeepsOnlyTechnicalIdentity",
    ):
        assert test_name in instrumented_source
    assert "ReactiveCircus/android-emulator-runner@e89f39f1abbbd05b1113a29cf4db69e7540cae5a" in workflow
    assert ":app:connectedDebugAndroidTest" in workflow
    assert "python3 tools/verify_instrumented_tests.py" in workflow


def test_android_outbox_persists_exact_packets_and_per_author_progress():
    outbox = (CORE / "RelayOutbox.kt").read_text(encoding="utf-8")
    progress = (CORE / "SyncProgressStore.kt").read_text(encoding="utf-8")
    android_store = (APP / "AndroidSyncStoreFactory.kt").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))
    instrumented_source = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )

    for marker in (
        'put("base_seq", baseSeq)', 'put("entry_id", entry.eid)', 'put("command_id", entry.commandId)',
        "PersistentJson.bytes(body)", "state.packet?.let { return it.toPacket() }",
        "storage.write(encode(updated))", "if (packet.kind == RelayPacketKind.JOURNAL) nextCursor else state.baseSeq",
        'const val MAX_JOURNAL_ENTRY_BYTES = 1024 * 1024', 'const val MAX_COMMAND_BYTES = 256 * 1024',
        '"dd.MM.yyyy HH:mm"', 'TimeZone.getTimeZone("Europe/Moscow")',
    ):
        assert marker in outbox
    assert "if (stamp.sequence <= current) return false" in progress
    assert "stamp.nodeId to stamp.sequence" in progress
    assert "noBackupFilesDir" in android_store and "AtomicFile" in android_store
    assert "SharedPreferences" not in outbox + progress + android_store
    for test_name in (
        "packet survives restart byte for byte", "command does not consume journal q",
        "failed atomic writes retain previous queue counters and packet",
        "progress is per author persistent and rejects equal or older snapshots",
    ):
        assert test_name in tests
    for test_name in (
        "atomicOutboxRestoresSamePacketAndAuthorCounters",
        "atomicProgressRestoresPerAuthorCursorsAndRejectsRollback",
    ):
        assert test_name in instrumented_source


def test_android_apply_is_encrypted_atomic_and_coordinated():
    progress = (CORE / "SyncProgressStore.kt").read_text(encoding="utf-8")
    coordinator = (CORE / "SyncCoordinator.kt").read_text(encoding="utf-8")
    factory = (APP / "AndroidSyncStoreFactory.kt").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))
    instrumented = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )

    for marker in (
        "fun apply(snapshot: MobileSnapshot", "SnapshotPolicy.preferred(stamp, current)",
        "val plaintext = key?.open(blob) ?: blob", "val blob = key?.seal(plaintext) ?: plaintext",
        "persist(updated)\n        state = updated", "if (key == null) return@let false",
    ):
        assert marker in progress
    for marker in (
        "client.readSnapshots()", "progress.wifiAfter(client.pcNode)",
        "SnapshotPolicy.stamp(candidate.snapshot, candidate.stamp.nodeId)",
        "progress.apply(it.snapshot, viaWifi)", "val sent = send()",
    ):
        assert marker in coordinator
    assert "fun progress(context: Context, nodeId: String, key: SyncKey)" in factory
    for test_name in (
        "encrypted snapshot and both cursors survive store recreation atomically",
        "failed apply write retains previous snapshot and both cursors",
        "relay reads applies and sends exactly one frozen journal packet",
        "invalid snapshot stops pass before send and preserves retry state",
    ):
        assert test_name in tests
    assert "atomicEncryptedSnapshotRestoresAcrossInstancesAndRejectsRollback" in instrumented


def test_android_pending_overlay_is_encrypted_recoverable_and_snapshot_confirmed():
    pending = (CORE / "PendingOverlayStore.kt").read_text(encoding="utf-8")
    outbox = (CORE / "RelayOutbox.kt").read_text(encoding="utf-8")
    coordinator = (CORE / "SyncCoordinator.kt").read_text(encoding="utf-8")
    factory = (APP / "AndroidSyncStoreFactory.kt").read_text(encoding="utf-8")
    verifier = (ANDROID / "tools" / "verify_instrumented_tests.py").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))
    instrumented = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )

    for marker in (
        "val plaintext = key.open(blob)", "val blob = key.seal(encode(updated))",
        "fun reconcile(queued: List<RelayQueuedEntry>)", "PendingPolicy.shouldPruneEdit",
        "PendingPolicy.shouldPruneCommand", "fun overlay(base: VerifiedSnapshot)",
        "persist(state.copy(edits = updated))\n            state = state.copy(edits = updated)",
    ):
        assert marker in pending
    assert "acknowledge(" not in pending and "SharedPreferences" not in pending
    assert '@SerialName("case_gid") val caseGid: String? = null' in outbox
    assert 'put("case_gid"' not in outbox
    assert "fun pending(context: Context, nodeId: String, key: SyncKey)" in factory
    assert "noBackupFilesDir" in factory and "pending-v1.json" in factory
    assert "AtomicFileBlobStorage(AtomicFile(file), PendingOverlayStore.MAX_STATE_BYTES)" in factory
    for marker in (
        "private val pending: PendingOverlayStore", "pending.reconcile(outbox.entries())",
        "base?.let(pending::prune)", "base?.let(pending::overlay)",
    ):
        assert marker in coordinator
    for test_name in (
        "encrypted edit survives restart and relay ack without premature pruning",
        "plan deadline writ and command project after restore and prune by snapshot",
        "failed overlay write retains state and outbox entries recover atomically",
        "conflicting author positions and foreign node fail without replacing overlay",
        "network ack retains overlay until a newer applied snapshot confirms q",
    ):
        assert test_name in tests
    assert "atomicPendingOverlaySurvivesAckAndRestoresEncrypted" in instrumented
    assert "atomicPendingOverlaySurvivesAckAndRestoresEncrypted" in verifier


def test_android_signed_access_uses_shared_ed25519_fixtures_and_mandatory_gate():
    from courtmon import license as license_module

    fixtures = ROOT / "tests" / "fixtures" / "signed_access"
    manifest = json.loads((fixtures / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["now"] == "2026-12-23 12:00:00"
    for name, expected in manifest["documents"].items():
        payload = license_module.verify_blob((fixtures / name).read_text(encoding="utf-8"))
        assert payload == expected, name

    signed = (CORE / "SignedDocuments.kt").read_text(encoding="utf-8")
    relay = (CORE / "RelayClient.kt").read_text(encoding="utf-8")
    state = (CORE / "PairingState.kt").read_text(encoding="utf-8")
    store = (CORE / "PairingStore.kt").read_text(encoding="utf-8")
    coordinator = (CORE / "SyncCoordinator.kt").read_text(encoding="utf-8")
    catalog = (ANDROID / "gradle" / "libs.versions.toml").read_text(encoding="utf-8")
    for marker in (
        "Ed25519PublicKeyParameters", "Ed25519Signer", "PersistentJson.bytes(payload)",
        "StrictBase64.decode(signatureElement.content, 64)", '!= "courtmon-license/1"',
        '!= "courtmon-role/1"', "GRACE_SECONDS", "FUTURE_SKEW_SECONDS",
    ):
        assert marker in signed
    assert "org.bouncycastle:bcprov-jdk18on" in catalog and 'bouncycastle = "1.87"' in catalog
    for marker in ("fun activate(", "fun refreshLicense(", '"/api/activate"', '"/api/license"', '"platform", "Android"'):
        assert marker in relay
    assert "licenseBlob" in state and "roleBlob" in state and "SignedDocuments.verifyAccess" in store
    for marker in (
        "private val access: AccessGate", "access.require(AccessOperation.VIEW)",
        "access.require(AccessOperation.SYNC)",
    ):
        assert marker in coordinator
    instrumented = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )
    assert "androidEd25519VerifiesSharedLicenseAndRoleAndRejectsTampering" in instrumented
    signed_instrumented = (
        ANDROID / "app" / "src" / "androidTest" / "java" / "ru" / "danchenko" /
        "courtmonitor" / "AndroidSignedDocumentsTest.kt"
    ).read_text(encoding="utf-8")
    # Fixtures подключены к тестовому APK, поэтому target application context их не видит.
    assert "InstrumentationRegistry.getInstrumentation().context" in signed_instrumented
    assert "ApplicationProvider.getApplicationContext" not in signed_instrumented


def test_android_activation_flow_commits_pairing_and_signed_access_atomically():
    flow = (CORE / "RelayActivationFlow.kt").read_text(encoding="utf-8")
    store = (CORE / "PairingStore.kt").read_text(encoding="utf-8")
    state = (CORE / "PairingState.kt").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))

    for marker in (
        "class RelayActivationFlow", "@Synchronized\n    fun activate(", "@Synchronized\n    fun refresh(",
        "val candidate = current.withPairing(pair, wifiPairToken)",
        "val access = clientFactory(candidate).activate(now)",
        "store.saveActivatedPairing(pair, wifiPairToken, access, now)",
        "store.saveAccess(access, now, expectedPairing = current)",
        "fun accessGate(): AccessGate = SignedAccessGate(store, clock)",
    ):
        assert marker in flow
    assert flow.count("val now = clock()") == 2
    for marker in (
        "fun saveActivatedPairing(", "if (current.isPaired) throw CoreException.badData",
        "SignedDocuments.verifyAccess(", "val next = candidate.withAccess(verified)", "writeState(next)",
        "expectedPairing: PairingState? = null", "!current.samePairing(expectedPairing)",
    ):
        assert marker in store
    assert "internal fun samePairing(other: PairingState): Boolean" in state
    assert "data().copy(licenseBlob = null, roleBlob = null)" in state
    for test_name in (
        "activation commits pairing license and role in one encrypted write and restores access gate",
        "refresh preserves pairing clears removed role and samples clock once",
        "invalid activation signature network error and failed write retain unpaired identity",
        "invalid refresh network error and failed write retain prior signed role",
        "refresh cannot transfer signed access to pairing replaced during network call",
        "primary flow rejects reactivation and refresh before relay pairing without network",
    ):
        assert test_name in tests


def test_android_repair_rotates_node_and_namespaces_every_channel_state():
    state = (CORE / "PairingState.kt").read_text(encoding="utf-8")
    store = (CORE / "PairingStore.kt").read_text(encoding="utf-8")
    factory = (APP / "AndroidSyncStoreFactory.kt").read_text(encoding="utf-8")
    verifier = (ANDROID / "tools" / "verify_instrumented_tests.py").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))
    instrumented = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )

    assert "fun reset(): PairingState = PairingState(installId, freshNodeId())" in state
    assert 'internal fun freshNodeId(): String = "android" + newGid().take(10)' in state
    assert 'if (current.isPaired) throw CoreException.badData("замена pairing требует reset с новым узлом")' in store
    assert "fun progress(context: Context, nodeId: String, key: SyncKey)" in factory
    assert '"sync/$nodeId/progress-v1.json"' in factory
    assert '"sync/progress-v1.json"' not in factory
    assert "if (!PairInfo.validNode(nodeId)) throw CoreException.badData" in factory
    for marker in ('"sync/$nodeId/outbox-v1.json"', '"sync/$nodeId/pending-v1.json"'):
        assert marker in factory
    assert "reset preserves install identity and rotates node to isolate old channels" in tests
    assert "reset rotates node and subsequent activation keeps fresh channel identity" in tests
    assert "resetRotatesNodeAndIsolatesOutboxPendingProgress" in instrumented
    assert "resetRotatesNodeAndIsolatesOutboxPendingProgress" in verifier


def test_android_activation_ui_uses_real_flow_and_protects_pair_code():
    activity = (APP / "MainActivity.kt").read_text(encoding="utf-8")
    pair = (CORE / "PairInfo.kt").read_text(encoding="utf-8")
    strings = (ANDROID / "app" / "src" / "main" / "res" / "values" / "strings.xml").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))
    instrumented = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )
    verifier = (ANDROID / "tools" / "verify_instrumented_tests.py").read_text(encoding="utf-8")

    assert "fun forRelayActivation(): PairInfo" in pair
    assert "PairInfo(key, gist, token, version, relay, activationKey, null, telegramBotUserId)" in pair
    assert "relay activation explicitly drops wifi one time code and rejects non relay pairs" in tests
    for marker in (
        "Executors.newSingleThreadExecutor()", "PairInfo.parse(raw).forRelayActivation()",
        "runTask({ flow.activate(pair) }, ::renderState)", "runTask(flow::refresh, ::renderState)",
        "runTask(store::reset)", "private fun <T> runTask", "AlertDialog.Builder(this)", "View.IMPORTANT_FOR_AUTOFILL_NO",
        "isSaveEnabled = false", "pairInput.text.clear()", "state.access(now)",
        "worker.shutdownNow()", "if (destroyed) return@post",
    ):
        assert marker in activity
    assert activity.count("pairInput.text.clear()") == 2
    assert "Log." not in activity and "core_stage_status" not in activity + strings
    for test_name in (
        "activationScreenRejectsInvalidCodeWithoutPersistingSecrets",
        "pairedScreenResetRotatesNodeAfterExplicitConfirmation",
    ):
        assert test_name in instrumented and test_name in verifier


def test_android_sync_runtime_binds_pairing_per_node_stores_and_manual_relay():
    runtime = (CORE / "SyncRuntime.kt").read_text(encoding="utf-8")
    android_runtime = (APP / "AndroidSyncRuntime.kt").read_text(encoding="utf-8")
    activity = (APP / "MainActivity.kt").read_text(encoding="utf-8")
    tests = "\n".join(path.read_text(encoding="utf-8") for path in (ANDROID / "core" / "src" / "test").rglob("*.kt"))
    instrumented = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )
    verifier = (ANDROID / "tools" / "verify_instrumented_tests.py").read_text(encoding="utf-8")

    for marker in (
        "class SyncRuntime", "if (!expected.isPaired || outbox.nodeId != expected.nodeId)",
        "current.samePairing(expected)", "SignedAccessGate", "fun current(): VerifiedSnapshot?",
        "fun relay(): SyncPass", "fun wifi(): SyncPass", "ChannelErrorKind.UNAUTHORIZED",
    ):
        assert marker in runtime
    for marker in (
        "AndroidSyncStoreFactory.outbox(app, state.nodeId)",
        "AndroidSyncStoreFactory.progress(app, state.nodeId, key)",
        "AndroidSyncStoreFactory.pending(app, state.nodeId, key)",
        "if (state.relay == null) null else RelayClient(state)",
        "if (state.wifi == null) null else WifiChannel(state)",
    ):
        assert marker in android_runtime
    for marker in (
        "AndroidSyncRuntimeFactory.create(this, store, state).relay()",
        "syncButton.isEnabled = !value", "state.isPaired && state.relay != null",
        "current.snapshot.cases.size", "private fun <T> runTask",
    ):
        assert marker in activity
    assert "runStateTask" not in activity
    for test_name in (
        "relay runtime applies persists restores and sends one frozen packet",
        "failed ack retains frozen packet for restored runtime retry",
        "reset and re-pairing invalidate old runtime before network and preserve packet",
        "missing channel unpaired state and mismatched node fail closed",
    ):
        assert test_name in tests
    assert "wifiOnlyPairingDoesNotExposeRelaySyncControl" in instrumented
    assert "wifiOnlyPairingDoesNotExposeRelaySyncControl" in verifier


def test_android_network_uses_bounded_https_pinned_wifi_and_frozen_packets():
    transport = (CORE / "HttpsTransport.kt").read_text(encoding="utf-8")
    relay = (CORE / "RelayClient.kt").read_text(encoding="utf-8")
    wifi = (CORE / "WifiChannel.kt").read_text(encoding="utf-8")
    policy = (CORE / "WifiPacketPolicy.kt").read_text(encoding="utf-8")
    tls = (CORE / "PinnedWifiTls.kt").read_text(encoding="utf-8")
    outbox = (CORE / "RelayOutbox.kt").read_text(encoding="utf-8")
    instrumented = "\n".join(
        path.read_text(encoding="utf-8") for path in (ANDROID / "app" / "src" / "androidTest").rglob("*.kt")
    )

    for marker in (
        "HttpsURLConnection", "instanceFollowRedirects = false", "connectTimeout = TIMEOUT_MS",
        "readTimeout = TIMEOUT_MS", "setFixedLengthStreamingMode(body.size)", "readBounded(",
        "connection.disconnect()", 'connection.setRequestProperty("Accept-Encoding", "identity")',
    ):
        assert marker in transport
    assert "trustAll" not in transport + tls and "ALLOW_ALL" not in transport + tls
    assert "body = packet.body" in relay
    assert "journalMismatch = isJournal" in relay
    assert "SnapshotPolicy.stamp(snapshot, item.nodeId)" in relay
    assert "outbox.acknowledgeWifi(packet.id)" in wifi
    assert "fun acknowledgeWifi" in outbox
    assert 'put("entry_id", packet.entry.eid)' in policy
    assert 'put("command_id", commandId)' in policy
    assert 'put("base_seq"' not in policy and 'put("node_id"' not in policy
    assert 'MessageDigest.getInstance("SHA-256")' in tls
    assert "leaf.checkValidity(now)" in tls and "serverAuth is required" in tls
    for test_name in (
        "pinnedHttpsPairSucceedsWithoutSan", "wrongSpkiPinIsRejectedByRealTlsHandshake",
        "redirectWithPairingCredentialsIsRejected",
    ):
        assert test_name in instrumented
    fixtures = ANDROID / "app" / "src" / "androidTest" / "assets" / "test_tls"
    assert (fixtures / "test_server_cert.der").is_file()
    assert (fixtures / "test_server_key_pkcs8.der").is_file()
