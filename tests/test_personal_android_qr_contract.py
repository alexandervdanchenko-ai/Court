"""Portable source contracts for the dedicated on-device QR scan path."""
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
A=ROOT/"android/personal"
SRC=A/"src/main/java/ru/danchenko/courtmonitor/personal"
ANDROID="{http://schemas.android.com/apk/res/android}"


def test_qr_scanner_private_optional_camera_and_pinned_dependency():
    manifest=ET.parse(A/"src/main/AndroidManifest.xml").getroot()
    assert any(p.attrib.get(ANDROID+"name")=="android.permission.CAMERA" for p in manifest.findall("uses-permission"))
    assert any(p.attrib.get(ANDROID+"name")=="android.hardware.camera" and p.attrib.get(ANDROID+"required")=="false"
               for p in manifest.findall("uses-feature"))
    scan=next(a for a in manifest.findall("application/activity")
              if a.attrib.get(ANDROID+"name")==".PersonalQrScanActivity")
    assert scan.attrib.get(ANDROID+"exported")=="false" and not scan.findall("intent-filter")
    build=(A/"build.gradle.kts").read_text(encoding="utf-8")
    assert 'implementation("com.journeyapps:zxing-android-embedded:4.3.0")' in build
    assert 'applicationId = "ru.danchenko.courtmonitor.personal"' in build


def test_qr_scanner_only_local_camera_no_link_or_picture_persistence():
    scan=(SRC/"PersonalQrScanActivity.kt").read_text(encoding="utf-8")
    assert "FLAG_SECURE" in scan and "BarcodeFormat.QR_CODE" in scan
    assert "requestPermissions(arrayOf(Manifest.permission.CAMERA)" in scan
    assert "scanner.pause()" in scan and "override fun onPause()" in scan
    assert 'raw.startsWith("courtmon://pair-personal?")' in scan
    assert "size<=2048" in scan and "Intent().putExtra(EXTRA_CODE,raw)" in scan
    assert all(x not in scan for x in ("ACTION_VIEW","HttpRequest","WebView","ClipboardManager","Log.d","Log.i","saveBitmap","FileOutputStream"))


def test_local_pairing_visible_without_remote_origin_and_requires_confirmation():
    a=(SRC/"PersonalActivity.kt").read_text(encoding="utf-8")
    assert "Сканировать QR-код с ПК" in a
    assert "Intent(this,PersonalQrScanActivity::class.java)" in a
    assert "requestPermissions(" not in a
    assert "data?.removeExtra(PersonalQrScanActivity.EXTRA_CODE)" in a
    assert "pendingQr=null;pendingScanNotice=null" in a
    confirm=a.split("private fun confirmPair",1)[1].split("private fun pair(",1)[0]
    assert confirm.index("PersonalReaderPair.parse(")<confirm.index('setPositiveButton("Подключить")')
    assert "candidate.origin.host" in confirm and "candidate.isLan" in confirm
    assert "if(isActive())pair(code,detailChoice?.isChecked==true)" in confirm
    assert "isChecked=false" in confirm
    assert "pairingDialog?.dismiss()" in a
    assert "PersonalReaderRecord(result.pairingCode ?: record.code,result.cursor)" in a
    assert "localOnly=result.localOnly" in a
    assert "Локальный доступ ПК подтверждён" in a
    account=a.split("private fun account(",1)[1]
    assert account.index("доступно личное подключение по QR")<account.index("Сканировать QR-код с ПК")<account.index("Применить код")
    refresh=a.split("private fun refresh(retryBinding:String?=null)",1)[1].split("private fun startQrScanner",1)[0]
    assert "PersonalReaderPair.parse(record.code,BuildConfig.PERSONAL_ORIGIN)" in refresh
    assert "retryBinding!=null && (binding!=retryBinding" in refresh
    assert refresh.index("binding!=retryBinding") < refresh.index("loadRecord(id,record,false)")
    assert "PERSONAL_ORIGIN.isEmpty()" not in refresh
