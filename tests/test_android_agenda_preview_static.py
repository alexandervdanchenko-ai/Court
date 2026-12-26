"""Static source-boundary gate only; not a merged APK/manifest or native runtime test."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

BASE = "android/app/"
ANDROID = "{http://schemas.android.com/apk/res/android}"
TOOLS = "{http://schemas.android.com/tools}"


def check_preview(read):
    gradle = read(BASE + "build.gradle.kts")
    assert gradle.count('create("agendaPreview")') == 1
    assert 'initWith(getByName("debug"))' in gradle
    assert 'applicationIdSuffix = ".agendapreview"' in gradle
    assert 'isDebuggable = true' in gradle
    assert gradle.count('buildConfigField("boolean", "COMMERCIAL_READER_EXPERIMENTAL", "false")') == 2
    assert gradle.count(r'buildConfigField("String", "COMMERCIAL_READER_ORIGIN", "\"\"")') == 2
    assert gradle.count('getByName("agendaPreview").java.srcDir("src/debug/java")') == 1
    assert not re.search(r'getByName\("release"\).*?(agendaPreview|src/debug)', gradle)

    base = ET.fromstring(read(BASE + "src/main/AndroidManifest.xml"))
    base_names = {a.attrib[ANDROID+"name"] for a in base.findall("application/activity")}
    assert base_names == {".MainActivity", ".CommercialReaderActivity"}
    preview = ET.fromstring(read(BASE + "src/agendaPreview/AndroidManifest.xml"))
    permissions = preview.findall("uses-permission")
    assert len(permissions) == 1
    assert permissions[0].attrib == {
        ANDROID+"name": "android.permission.INTERNET", TOOLS+"node": "remove"
    }
    app = preview.find("application")
    assert app is not None and "SYNTHETIC AGENDA PREVIEW" in app.attrib[ANDROID+"label"]
    activities = {a.attrib[ANDROID+"name"]: a for a in app.findall("activity")}
    assert set(activities) == base_names | {".CommercialAgendaPreviewActivity"}
    for name in base_names:
        assert activities[name].attrib[TOOLS+"node"] == "remove"
    entry = activities[".CommercialAgendaPreviewActivity"]
    assert entry.attrib[ANDROID+"exported"] == "true"
    assert entry.find("intent-filter/action").attrib[ANDROID+"name"] == "android.intent.action.MAIN"
    assert entry.find("intent-filter/category").attrib[ANDROID+"name"] == "android.intent.category.LAUNCHER"
    assert not any(app.findall(tag) for tag in ("service", "receiver", "provider"))
    activity = read(BASE + "src/agendaPreview/java/ru/danchenko/courtmonitor/CommercialAgendaPreviewActivity.kt")
    renderer = read(BASE + "src/debug/java/ru/danchenko/courtmonitor/CommercialPublicAgendaFixtureView.kt")
    assert activity.count("CommercialPublicAgendaFixtureView.create(this, agenda, today,") == 2
    assert "val today = LocalDate.of(2028,2,29)" in activity
    assert 'allowedModes = listOf(CommercialAgendaPeriod.CASES), ownsInsets = false' in activity
    assert 'allowedModes = listOf(CommercialAgendaPeriod.DAY, CommercialAgendaPeriod.WEEK,' in activity
    assert 'CommercialAgendaPeriod.MONTH), ownsInsets = false' in activity
    assert 'val casesTab = tab("Дела")' in activity and 'val calendarTab = tab("Календарь")' in activity
    assert 'val bottom = RadioGroup(this)' in activity and 'RadioButton(this)' in activity
    assert 'minHeight = dp(48)' in activity
    assert 'cases.visibility = if (selectedCases) View.VISIBLE else View.GONE' in activity
    assert 'calendar.visibility = if (selectedCases) View.GONE else View.VISIBLE' in activity
    assert 'root.addView(host, LinearLayout.LayoutParams(-1, 0, 1f))' in activity
    assert 'root.addView(bottom, LinearLayout.LayoutParams(-1, ViewGroup.LayoutParams.WRAP_CONTENT))' in activity
    assert 'setOnApplyWindowInsetsListener(root)' in activity
    assert 'if (ownsInsets) ViewCompat.setOnApplyWindowInsetsListener(list)' in renderer
    assert 'if (modes.size > 1) header.addView(mode)' in renderer
    assert "WindowCompat.setDecorFitsSystemWindows(window,false)" in activity
    assert "ViewCompat.requestApplyInsets(root)" in activity
    assert "list.addHeaderView(header,null,false)" in renderer
    rows = re.findall(r'PersonalReaderCase\(("[^"\n]*"),("[^"\n]*"),("[^"\n]*"),("[^"\n]*")\)', activity)
    assert len(rows) == activity.count("PersonalReaderCase(") == 10
    assert all(r[0].startswith('"ТЕСТ-') and r[1].startswith('"Учебный суд') for r in rows)
    # No actual case URLs or extended v4/v5 model passed to the preview.
    assert "https://" not in activity
    for forbidden in ("CommercialReaderGrant", "SharedLinkPageReceiver", "ScopedPublicPresentation",
                      "PublicCourtMonitor", "HttpTransport", "getIntent(", "intent.", "getSharedPreferences(",
                      "PersonalCaseDetails(", "openFile", "startActivity(", "requestPermissions("):
        assert forbidden not in activity


def test_isolated_agenda_preview_boundary():
    root = Path(__file__).resolve().parents[1]
    check_preview(lambda path: (root / path).read_text(encoding="utf-8"))
