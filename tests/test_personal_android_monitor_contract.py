"""Static UI wiring checks only; Kotlin/device acceptance remains required."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / "android/personal/src/main/java/ru/danchenko/courtmonitor/personal/PersonalActivity.kt"


def section(source, start, end):
    return source.split(start,1)[1].split(end,1)[0]


def test_monitoring_is_explicit_manual_and_never_implicit_on_resume():
    source = A.read_text(encoding="utf-8")
    lifecycle = section(source, "override fun onResume()", "private fun refresh()")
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
    assert "monitorStore().disconnect();store().disconnect()" in source
    assert "wipe=true" in source
