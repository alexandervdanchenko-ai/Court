"""Source boundary only; this does not assert a compiled/installed reader is enabled."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = "android/app/src/main/java/ru/danchenko/courtmonitor/CommercialReaderActivity.kt"

def check_reader(source):
    assert "CommercialReaderGrant.available(BuildConfig.COMMERCIAL_READER_EXPERIMENTAL," in source
    assert "if (!allowed) { finish(); return }" in source
    assert "CommercialPublicAgenda.create(source)" in source
    assert "agenda.select(period, anchor)" in source
    assert '"Дела", "День", "Неделя", "Месяц"' in source
    assert "CommercialPublicAgenda.shift(period, anchor, delta)" in source
    assert "if (!viewAdmitted()) return@setOnItemClickListener" in source
    assert "case.hearingDate" in source and "case.hearingTime" in source
    assert "Стороны, тип заседания, зал и ссылка не предоставлены данным источником." in source
    assert "case.details" not in source and "case.publicUrl" not in source
    hide = source.split("private fun hideRows()", 1)[1].split("private fun display()", 1)[0]
    assert "detail?.dismiss(); detail = null" in hide
    assert "rows.setOnItemClickListener(null)" in hide and "rows.adapter = null" in hide
    assert 'summary.text = ""' in hide and 'dateLabel.text = ""' in hide
    clear = source.split("private fun clearSession()", 1)[1].split("private fun setButtons", 1)[0]
    assert "result = null" in clear and "grant = null" in clear and "hideRows()" in clear
    assert "period = CommercialAgendaPeriod.CASES" in clear
    pause = source.split("override fun onPause()", 1)[1].split("override fun onDestroy()", 1)[0]
    assert "resumed = false" in pause and "clearSession()" in pause
    read = source.split("private fun read(candidate", 1)[1].split("private fun render()", 1)[0]
    assert "result = null" in read and "hideRows()" in read
    for forbidden in ("SharedPreferences", "FileOutputStream", "SharedLinkPageReceiver", "PublicCourtMonitor", "http://", "https://", "startActivity(", "requestPermissions("):
        assert forbidden not in source

def test_gated_commercial_reader_agenda_boundary():
    check_reader((ROOT / APP).read_text(encoding="utf-8"))
