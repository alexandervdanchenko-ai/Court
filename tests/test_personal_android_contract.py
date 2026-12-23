"""Portable checks of commercial Android source and shared native fixture."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / "android"
PERSONAL = A / "personal/src/main"
CORE = A / "core/src/main/kotlin/ru/danchenko/courtmonitor/core"


def test_android_personal_target_is_separate_and_has_no_billing():
    settings = (A / "settings.gradle.kts").read_text(encoding="utf-8")
    build = (A / "personal/build.gradle.kts").read_text(encoding="utf-8")
    manifest = (PERSONAL / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'include(":app")' in settings and 'include(":personal")' in settings
    assert 'applicationId = "ru.danchenko.courtmonitor.personal"' in build
    assert 'orElse("")' in build and "PERSONAL_ORIGIN" in build
    assert 'android:allowBackup="false"' in manifest and 'android:usesCleartextTraffic="false"' in manifest
    assert "BILLING" not in manifest and "android.permission.INTERNET" in manifest
    assert "legacy" not in build.split("dependencies",1)[1]
    activity = (PERSONAL / "java/ru/danchenko/courtmonitor/personal/PersonalActivity.kt").read_text(encoding="utf-8")
    for forbidden in ("store.command", "RelayActivationFlow", "Google Play Billing", "Оплатить", "Продлить", "checkout", "WebView"):
        assert forbidden not in activity
    assert "subscriptionUntil" in activity and "accessUntil" in activity
    assert "snapshot=null;access=null" in activity and "override fun onPause()" in activity


def test_android_personal_reader_bounds_and_encrypted_record():
    code = (CORE / "PersonalReader.kt").read_text(encoding="utf-8")
    storage = (PERSONAL / "java/ru/danchenko/courtmonitor/personal/PersonalStorage.kt").read_text(encoding="utf-8")
    assert '"/api/sync/snapshot"' in code and 'HttpRequest(url,"GET"' in code
    assert "MAX_RESPONSE_BYTES=6*1024*1024" in code
    assert "cipher.updateAAD" in code and "actual!=hash" in code
    assert "seq<previous.sequence" in code
    assert "storage.write(blob)" in code and "cipher.seal(plain)" in code
    assert "courtmonitor.personal.v3.reader" in storage and "noBackupFilesDir" in storage
    assert "AtomicFile" in storage and "stream.fd.sync()" in storage
    assert "setRandomizedEncryptionRequired(true)" in storage
    assert "SharedPreferences" not in storage
    tests = (A / "core/src/test/kotlin/ru/danchenko/courtmonitor/core/PersonalReaderTest.kt").read_text(encoding="utf-8")
    assert "personal_v3.json" in tests and "pythonFixtureAndGetRequest" in tests
