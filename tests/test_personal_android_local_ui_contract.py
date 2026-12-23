"""Static host integration contract only, not Android/Keystore acceptance."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = ROOT / "android/personal/src/main/java/ru/danchenko/courtmonitor/personal"


def read(name):
    return (P / name).read_text(encoding="utf-8")


def section(source, start, end):
    return source.split(start, 1)[1].split(end, 1)[0]


def test_local_panels_preserve_existing_pc_views_and_lease_refresh():
    activity = read("PersonalActivity.kt")
    render = section(activity, "private fun render()", "// The autonomous mode")
    assert '"Мой реестр"' in render and '"Реестр ПК"' in render
    assert '"Мой календарь"' in render and '"Заседания ПК"' in render
    early = section(render, "if(localScreen>=0 && displayedLocalScreen==localScreen", "if(displayedLocalScreen>=0)")
    assert "refreshLocalPanels()" in early and "scheduleCopyExpiry();return" in early
    assert "setContentView" not in early
    assert "tab==1->calendar()" in render and "else->cases()" in render
    assert "tab==3->monitors()" in render and "tab==2->account(draft)" in render
    assert activity.count("Executors.newSingleThreadExecutor()") == 1
    assert "worker.shutdown()" in activity and "worker.shutdownNow()" not in activity
    for start, end in [("override fun onPause()", "override fun onDestroy()"),
                       ("override fun onDestroy()", "private fun store()")]:
        lifecycle = section(activity, start, end)
        assert "closeLocalPanels()" in lifecycle
    assert "registryPanel?.hidePanel()" in activity and "calendarPanel?.close()" in activity


def test_distinct_local_keys_and_no_erase_on_pc_disconnect():
    storage = read("PersonalStorage.kt")
    assert 'context.noBackupFilesDir' in storage and "AtomicFile" in storage
    assert '"courtmonitor.local-calendar.v1"' in storage and '"local-calendar-v1","calendar.bin"' in storage
    assert '"courtmonitor.local-registry.v1"' in storage and '"local-registry-v1","registry.bin"' in storage
    assert '"courtmonitor.local-snapshot.v1"' in storage and '"local-snapshot-v1","snapshot.bin"' in storage
    assert '"courtmonitor.local-monitor.v1"' in storage
    disconnect = section(read("PersonalActivity.kt"), "private fun disconnect()", "private fun dp(")
    assert "copyStore().disconnect()" in disconnect and "store().disconnect()" in disconnect
    assert "registryStore" not in disconnect and "CalendarStore" not in disconnect


def test_live_only_import_and_recheck_before_local_write():
    activity = read("PersonalActivity.kt")
    pc = section(activity, "private fun registryPc()", "private fun refreshLocalPanels()")
    assert "!isActive() || !liveCurrent()" in pc
    assert "monitorBinding" in pc and "offlineCopy" not in pc
    registry = read("LocalRegistryPanel.kt")
    assert "@Volatile private var authorizedPc" in registry
    assert "authorizedPc=null;dialogPc=null" in registry
    assert "dialogPc?.let{!samePc(it)}" in registry
    assert "PersonalReaderDisplayPolicy.accessCurrent(it.access,now())" in registry
    for op in ("refreshImported", "importSelected", "linkManual", "resolveConflict"):
        assert "requirePc(captured);it." + op in registry
    assert "Удалить локальную запись?" in registry and "ПК не удаляется" in registry


def test_calendar_projection_uses_bounded_snapshot_and_no_implicit_scheduling():
    activity = read("PersonalActivity.kt")
    provider = section(activity, "private fun localCalendar()", "private fun render()")
    assert "visibleSnapshot(now)" in provider and "offlineNotice(now)" in provider
    assert "CalendarImportedView(data?.cases.orEmpty(),note)" in provider
    calendar = read("PersonalCalendarPanel.kt")
    assert "today().minusDays(30)" in calendar
    assert "fresh.rows!=importedRows || fresh.notice!=importedLabel" in calendar
    assert "preserveScroll=true" in calendar and "setSelectionFromTop" in calendar
    assert "Судебные заседания · только чтение" in calendar
    assert "системные уведомления ещё не подключены" in calendar
    assert "FLAG_SECURE" in calendar and "IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS" in calendar
    assert "Удалить личную запись?" in calendar
    assert "AlarmManager" not in calendar and "WorkManager" not in calendar
