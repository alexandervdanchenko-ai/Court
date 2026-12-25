"""Host contracts for confirmed standalone URL identity and cached calendar projection."""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "android/personal/src/main/java/ru/danchenko/courtmonitor/personal"
CORE = ROOT / "android/core/src/main/kotlin/ru/danchenko/courtmonitor/core"

def read(path, name):
    return (path / name).read_text(encoding="utf-8")

def test_url_only_save_then_explicit_preview_and_separate_confirmation():
    panel = read(APP, "LocalRegistryPanel.kt")
    assert '"По официальной ссылке"' in panel
    assert "PublicMonitorLink.fromUserInput(values[0].trim())" in panel
    assert "it.addManual(LocalCaseFields(publicUrl=url),now=now())" in panel
    part = panel.split("private fun promptIdentity", 1)[1].split("private fun showAddManual", 1)[0]
    assert part.index('confirm("Получить реквизиты с сайта суда?"') < part.index("PublicCourtMonitor.discoverIdentity(url,now())")
    assert part.index('confirm("Подтвердить реквизиты дела?"') < part.index("it.confirmDiscoveredIdentity(record.id,record.revision,found,true,now())")
    assert "backgroundEpoch!=epoch" in part and "captured.revision!=record.revision" in part
    core = read(CORE, "LocalCaseRegistry.kt").split("fun confirmDiscoveredIdentity", 1)[1].split("fun archive(", 1)[0]
    assert "require(confirmed" in core and "now-600" in core and "old.pc==null" in core
    assert "old.stage==LocalCaseStage.ACTIVE" in core and "publicIdentity(before.publicUrl)==publicIdentity(fields.publicUrl)" in core
    assert "before.number.isBlank() || before.number==fields.number" in core and "checkUrl(fields,id)" in core

def test_local_calendar_reads_only_current_cached_observation_no_pc_lease_required():
    runtime = read(APP, "IndependentMonitorJobService.kt")
    provider = runtime.split("fun calendar(context:Context)", 1)[1].split("fun resume(", 1)[0]
    assert "IndependentCalendarProjection.project(registry,record)" in provider
    assert "PublicCourtMonitor.check" not in provider and "PersonalReaderProtocol" not in provider
    core = read(CORE, "IndependentCalendarProjection.kt")
    projection=core.split("fun project(",1)[1].split("fun confirmedHearing(",1)[0]
    assert "registry.registryId!=record.registryId" in projection and "registry.active().mapNotNull" in projection
    assert "registry.monitorCandidate(row.id) ?:return@mapNotNull null" in projection
    assert "val finding=record.finding(case) ?:return@mapNotNull null" in projection
    assert "val observation=finding.observation ?:return@mapNotNull null" in projection
    assert "confirmedHearing(case,observation)?.copy(lastAttempt=finding.lastAttempt,lastError=finding.lastError" in projection
    assert "pendingClaimStartedAt=record.schedule.active?.takeIf{it.ref==case.caseRef}?.startedAt" in projection
    hearing=core.split("fun confirmedHearing(",1)[1]
    assert "case.caseRef!=observation.caseRef" in hearing and "case.publicUrl!=observation.publicUrl" in hearing and "case.uid!=observation.uid" in hearing
    assert "observation.nextHearing ?:return null" in hearing
    assert "dateTime.matchEntire(raw)" in hearing and "LocalTime.parse(clock)" in hearing
    assert 'if(mgs)event?.hearingType ?:"unknown"' in hearing
    assert "emptyList(),emptyList(),false" in core and "distinct().singleOrNull()" in core
    panel=read(APP,"PersonalCalendarPanel.kt")
    assert "val localResult=runCatching{loadLocal()}" in panel and "localEntries=emptyList()" in panel
    assert "!entry.latestAttemptVerified || importedRows.none" in panel
    assert "IndependentCalendarProjection.sameConfirmedHearing(pc,entry.case)" in panel
    duplicate=core.split("fun sameConfirmedHearing(",1)[1].split("internal fun kind(",1)[0]
    for marker in ("samePublicCase(a,b)","a.number!=b.number","a.courtName!=b.courtName","a.instance!=b.instance","a.uid!=b.uid",
                   "x.hearingDate==y.hearingDate","x.hearingTime!=null","x.hearingTime==y.hearingTime",
                   'x.hearingType!="unknown"',"x.hearingType==y.hearingType","x.room.isNotBlank()","x.room==y.room"):
        assert marker in duplicate
    assert "Телефон · последняя проверка" in panel and "ПК · снимок" in panel
    assert "localEntries.contains(entry)" in panel and "PersonalPublicDetailView.create(activity,entry.case" in panel
