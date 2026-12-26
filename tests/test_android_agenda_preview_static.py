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

def check_pc_status_example_preview(read):
    activity = read(BASE + "src/agendaPreview/java/ru/danchenko/courtmonitor/CommercialAgendaPreviewActivity.kt")
    reducer = read("android/core/src/main/kotlin/ru/danchenko/courtmonitor/core/CommercialForegroundPcStatus.kt")
    assert 'val pcStatusTab = tab("Проверка ПК")' in activity
    assert "listOf(casesTab, calendarTab, pcStatusTab)" in activity
    assert "host.addView(pcStatus, FrameLayout.LayoutParams(-1, -1))" in activity
    assert "showCases(checkedId == casesTab.id)" in activity
    assert "if (checkedId == pcStatusTab.id)" in activity
    assert "cases.visibility = View.GONE" in activity and "calendar.visibility = View.GONE" in activity
    assert "pcStatus.visibility = if (checkedId == pcStatusTab.id) View.VISIBLE else View.GONE" in activity
    assert "showTab(casesTab.id)" in activity
    panel = activity.split("private fun createPcStatusExamples(): ScrollView {", 1)[1]
    assert "Учебный экран: ПК не подключён, запросы не отправляются. Ни одна проверка не выполнялась." in panel
    assert 'panel.addView(exampleLabel("Пример: " + message, 16f, 12))' in panel
    assert 'return ScrollView(this).apply' in panel and "isFillViewport = true" in panel
    expected = dict(re.findall(r'View\.(\w+) -> "([^"\n]+)"', reducer))
    assert len(expected) == 11
    assert 'exampleLabel("' + expected.pop("NONE") + '", 22f, 8)' in panel
    block = panel.split("val statusExamples = listOf(", 1)[1].split(")", 1)[0]
    examples = re.findall(r'"([^"\n]+)"', block)
    assert examples == list(expected.values()) and len(examples) == 10
    # Deliberately static descriptions. No fabricated authenticated snapshot,
    # no call site into the internal reducer, no action controls or I/O.
    for forbidden in ("CommercialForegroundPcStatus", "VerifiedSnapshot", ".accept(", ".begin(",
                      "setOnClickListener", "Button(", "EditText", "intent", "requestPermissions", "http"):
        assert forbidden not in panel
    assert "import ru.danchenko.courtmonitor.core.CommercialForegroundPcStatus" not in activity


def test_pc_status_example_preview_boundary():
    root = Path(__file__).resolve().parents[1]
    check_pc_status_example_preview(lambda path: (root / path).read_text(encoding="utf-8"))
