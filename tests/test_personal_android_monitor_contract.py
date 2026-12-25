"""Static UI wiring checks only; Kotlin/device acceptance remains required."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / "android/personal/src/main/java/ru/danchenko/courtmonitor/personal/PersonalActivity.kt"


def section(source, start, end):
    return source.split(start,1)[1].split(end,1)[0]


def test_monitoring_is_explicit_manual_and_never_implicit_on_resume():
    source = A.read_text(encoding="utf-8")
    lifecycle = section(source, "override fun onResume()", "private fun refresh(")
    assert "else if(!scannerOpen && tab!=3) refresh()" in lifecycle
    assert "runLocalMonitor()" not in lifecycle
    assert "loadLocalMonitor()" in lifecycle
    assert "monitorGeneration++" in lifecycle
    run = section(source, "private fun runLocalMonitor()", "private fun monitors()")
    assert "!state.enabled" in run
    assert "if(!saved.enabled" in run
    assert "if(!localRunCurrent(id))return@execute" in run
    assert "if(!active || monitorGeneration!=id)return@execute" in run
    assert "Thread.sleep(1000)" in run
    assert source.count("runLocalMonitor()") == 2  # declaration + explicit button
    assert "WorkManager" not in source


def test_monitoring_does_not_report_errors_as_success_or_erase_evidence():
    source = A.read_text(encoding="utf-8")
    run = section(source, "private fun runLocalMonitor()", "private fun monitors()")
    assert "PublicCourtStatus.VERIFIED" in run and "PublicCourtStatus.UNCHANGED" in run
    assert "saved.observed(observation,result.changed)" in run
    assert "saved.failed(ref,reason,time)" in run
    assert "PublicCourtMonitor.support(entry.case)" in run and "!entry.identityConflict" in run
    assert "store.save(saved)" in run
    assert "не подтверждено" in run
    assert "Последняя попытка" in source and "Выявлены изменения" in source


def test_selection_requires_confirmed_lan_and_off_preserves_saved_data():
    source = A.read_text(encoding="utf-8")
    choose = section(source, "private fun chooseMonitorCases()", "private fun toggleMonitor(")
    assert "monitorBinding" in choose and "PersonalReaderDisplayPolicy.accessCurrent" in choose
    assert "PublicCourtMonitor.support" in choose and "groupingBy" in choose
    assert "setMultiChoiceItems" in choose and "if(!conflict(options[index]))" in choose
    toggle = section(source, "private fun toggleMonitor(", "private fun monitorError(")
    assert "copy(enabled=false)" in toggle
    assert 'setPositiveButton("Включить")' in toggle
    assert "copy(enabled=true)" in toggle
    disconnect = section(source, "private fun disconnect()", "private fun dp(")
    assert "monitorStore().disconnect()" in disconnect and "store().disconnect()" in disconnect
    assert "copyStore().disconnect()" in disconnect
    assert "wipe=true" in source


def test_local_personal_refresh_retains_bounded_copy_without_live_claim():
    source = A.read_text(encoding="utf-8")
    refresh = section(source, "private fun refresh(retryBinding:String?=null)", "private fun startQrScanner()")
    assert "retryBinding!=null && (binding!=retryBinding" in refresh
    assert "lanRecovery.currentBinding(System.currentTimeMillis()/1000,SystemClock.elapsedRealtime())!=retryBinding" in refresh
    assert refresh.index("binding!=retryBinding") < refresh.index("copyStore().load(") < refresh.index("loadRecord(id,record,false)")
    assert "begin(preservePersonal=true)" in refresh
    assert "copyStore().load(" in refresh
    begin = section(source, "private fun begin(", "private fun refresh(")
    assert "!preservePersonal" in begin and "!localOnly" in begin and "copyCurrent()" in begin
    display = section(source, "private fun visibleSnapshot(", "private fun begin(")
    assert "liveCurrent(now)" in display and "copyCurrent(now)" in display
    assert "Последняя синхронизация" in display
    assert "Локальная копия" in display
    read = section(source, "private fun loadRecord(", "private fun accept(")
    assert "PersonalLanOfflinePolicy.capture" in read and "copyStore().save(captured)" in read
    assert "LAN_SNAPSHOT_REJECTED" in read and "copyStore().disconnect()" in read
    assert "if(copyGranted(binding))PersonalLanOfflinePolicy.capture" in read
    assert "copyPreferences.getString(\"binding\",null)" in source
    assert "private fun enableLocalCopy()" in source and "private fun disableLocalCopy()" in source
    assert "retainLive" in read
    accept = section(source, "private fun accept(", "private fun disconnect()")
    assert "accessUntil-now-15" in accept
