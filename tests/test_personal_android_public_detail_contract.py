"""Public detail scope and native card wiring; no network or real case data."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"android/personal/src/main/java/ru/danchenko/courtmonitor/personal"
CORE=ROOT/"android/core/src/main/kotlin/ru/danchenko/courtmonitor/core"
def read(base,name):return (base/name).read_text(encoding="utf-8")


def test_phone_scope_is_explicit_bound_and_legacy_fallback_is_narrow():
    activity=read(BASE,"PersonalActivity.kt")
    assert 'personal-public-detail-consent' in activity
    assert 'detailGranted(binding:String?)' in activity and '==binding' in activity
    start=activity.split('val detailChoice=if(candidate.isLan)',1)[1].split('private fun pair(',1)[0]
    assert 'isChecked=false' in start and 'pair(code,detailChoice?.isChecked==true)' in start
    assert 'if(replacement)requestedDetails else detailGranted(binding)' in activity
    assert 'PersonalReaderProtocol.fetch(pair,previous,publicDetails=allowedDetails)' in activity
    assert 'snapshot=snapshot?.withoutDetails()' in activity and 'detailPreferences.edit().remove("binding")' in activity
    parser=read(CORE,"PersonalReader.kt")
    assert 'if(pair.isLan)headers["X-CourtMon-Snapshot-Schema"]=if(publicDetails)"5" else "4"' in parser
    assert 'if(requestedDetails && response.status==400)' in parser
    assert 'pair.isLan && publicDetails && version==5L' in parser
    assert 'if(hasDetails && (!monitor || version!=5L || !pair.isLan || !publicDetails))invalidResponse()' in parser
    assert 'withoutDetails()' in parser and 'details?.validated()' in parser


def test_native_cards_and_imported_hearings_open_only_exact_public_url():
    activity=read(BASE,"PersonalActivity.kt")
    assert 'PersonalPublicDetailView.create(this,c,notice,allowed' in activity
    assert 'openImported=::showCaseDetail' in activity
    calendar=read(BASE,"PersonalCalendarPanel.kt")
    assert 'importedCase=if(local==null)e.case else null,localEntry=local' in calendar and 'row?.importedCase?.let(openImported)' in calendar
    view=read(BASE,"PersonalPublicDetailView.kt")
    assert 'ListView(context)' in view and 'override fun getCount()=rows.size' in view
    assert 'PublicMonitorLink.safeUrl(raw) ?:return false' in view
    assert 'Intent(Intent.ACTION_VIEW,Uri.parse(safe)).addCategory(Intent.CATEGORY_BROWSABLE)' in view
    assert 'setNeutralButton("На сайте суда")' in view and '!linkAllowed() || !PublicCaseBrowser.open(context,url)' in view
    assert 'FLAG_SECURE' in view and 'setTextIsSelectable(false)' in view
    registry=read(BASE,"LocalRegistryPanel.kt")
    assert 'PersonalPublicDetailView.create(context,c,notice,allowed' in registry
    assert 'PublicMonitorLink.fromUserInput(raw)' in registry and 'showRecordActions' in registry
    data=read(CORE,"LocalCaseRegistry.kt")
    assert 'publicDetailsGenerated=source.publicDetailsGenerated' in data and 'publicDetails=null,publicDetailsGenerated=null' in data
    monitor=read(CORE,"LocalMonitorState.kt")
    assert 'source.copy(details=null)' in monitor and 'next.copy(details=null)' in monitor
