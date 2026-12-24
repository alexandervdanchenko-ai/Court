"""Source contract for personal Android opt-in JobScheduler (no device/network)."""
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
P = ROOT / "android/personal/src/main"
APP = P / "java/ru/danchenko/courtmonitor/personal"
NS = "{http://schemas.android.com/apk/res/android}"


def test_background_job_is_protected_and_only_explicitly_configured():
    manifest = ET.parse(P / "AndroidManifest.xml").getroot()
    service = next(el for el in manifest.findall("./application/service")
                   if el.get(NS + "name") == ".IndependentMonitorJobService")
    assert service.get(NS + "permission") == "android.permission.BIND_JOB_SERVICE"
    assert service.get(NS + "exported") == "true"
    assert service.get(NS + "directBootAware") != "true"
    assert any(el.get(NS + "name") == "android.permission.RECEIVE_BOOT_COMPLETED"
               for el in manifest.findall("uses-permission"))
    code=(APP / "IndependentMonitorJobService.kt").read_text(encoding="utf-8")
    assert code.count(".schedule(job)") == 1
    assert "store.save(next) // fail closed: persist explicit scope first" in code
    assert "setPersisted(true)" in code and "setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)" in code
    assert "setRequiresBatteryNotLow(true)" in code and "setRequiresStorageNotLow(true)" in code
    assert "scheduler(context).cancel(JOB_ID)" in code
    assert "isUserUnlocked!=true" in code
    assert "current.schedule.active!=work.claim || !current.schedule.enabled" in code
    assert "run.future?.cancel(true)" in code and "run.cancelled.set(true)" in code
    assert "PublicCourtMonitor.check(work.case,work.prior" in code
    for private_surface in ("PersonalReaderProtocol.fetch", "personalStore(", "getSharedPreferences(", "WebView", "ACTION_SEND"):
        assert private_surface not in code
    panel=(APP / "LocalRegistryPanel.kt").read_text(encoding="utf-8")
    assert "Фоновый мониторинг телефона" in panel and "Включить / сохранить" in panel
    assert "IndependentMonitorRuntime.configure" in panel and "IndependentMonitorRuntime.disable" in panel
    assert "Автономная проверка: результат" in panel and "IndependentMonitorRuntime.finding" in panel
    activity=(APP / "PersonalActivity.kt").read_text(encoding="utf-8")
    assert "IndependentMonitorRuntime.configure" not in activity
