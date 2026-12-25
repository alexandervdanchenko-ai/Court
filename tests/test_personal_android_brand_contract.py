"""Static contract for the mobile identity borrowed from the working desktop app."""
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
APP=ROOT/"android/personal/src/main"
ANDROID="{http://schemas.android.com/apk/res/android}"


def test_launcher_artwork_is_exact_working_ico_png():
    ico=(ROOT/"assets/app.ico").read_bytes()
    reserved,kind,count=struct.unpack_from("<HHH",ico)
    assert (reserved,kind)==(0,1)
    entries=[]
    for i in range(count):
        w,h,_,_,_,_,length,offset=struct.unpack_from("<BBBBHHII",ico,6+i*16)
        entries.append((w or 256,h or 256,ico[offset:offset+length]))
    source=next(data for w,h,data in entries if (w,h)==(256,256))
    assert source.startswith(b"\x89PNG\r\n\x1a\n")
    assert (APP/"res/mipmap-nodpi/court_icon.png").read_bytes()==source
    manifest=ET.parse(APP/"AndroidManifest.xml").getroot().find("application")
    assert manifest is not None
    assert manifest.attrib[ANDROID+"icon"]==manifest.attrib[ANDROID+"roundIcon"]=="@mipmap/court_icon"


def test_desktop_palette_and_scanner_style_are_consistent():
    light=ET.parse(APP/"res/values/themes.xml").getroot()
    night=ET.parse(APP/"res/values-night/themes.xml").getroot()
    styles={style.attrib["name"]:{item.attrib["name"]:item.text for item in style.findall("item")} for style in light.findall("style")}
    day=styles["Theme.CourtPersonal.Base"]
    previous=styles["Theme.CourtPersonal.LegacyLight.Base"]
    dark=styles["Theme.CourtPersonal.LegacyDark"]
    assert day["android:windowBackground"]=="#F6F7FA"
    assert day["android:colorAccent"]=="#5B3980"
    assert day["android:textColorPrimary"]=="#252A34"
    assert day["android:statusBarColor"]==day["android:navigationBarColor"]=="#F6F7FA"
    assert previous["android:windowBackground"]=="#ECF4F7"
    assert previous["android:colorAccent"]=="#910029"
    assert dark["android:windowBackground"]=="#181D24"
    assert dark["android:colorAccent"]=="#F5A5B9"
    for theme in (previous,dark):
        assert theme["android:statusBarColor"]==theme["android:navigationBarColor"]=="#39404B"
    assert night.findall("style")==[]
    assert light.find("style[@name='Theme.CourtPersonal']").attrib["parent"]=="Theme.CourtPersonal.Base"
    v29=ET.parse(APP/"res/values-v29/themes.xml").getroot()
    for theme in ("Theme.CourtPersonal","Theme.CourtPersonal.LegacyLight"):
        assert v29.find(f"style[@name='{theme}']/item[@name='android:forceDarkAllowed']").text=="false"

    for theme in (day,previous,dark):
        assert theme["android:fontFamily"]=="@font/inter_family"
    base=APP/"java/ru/danchenko/courtmonitor/personal"
    scanner=(base/"PersonalQrScanActivity.kt").read_text(encoding="utf-8")
    helper=(base/"CourtUi.kt").read_text(encoding="utf-8")
    assert "ui.style(this,CourtUi.Action.SECONDARY)" in scanner
    assert "ui.brandLine" in scanner
    assert "minHeight=dp(48);minimumHeight=dp(48)" in helper
    assert "state_focused" in helper and "state_selected" in helper



def test_main_personal_screens_use_brand_controls():
    activity=(APP/"java/ru/danchenko/courtmonitor/personal/PersonalActivity.kt").read_text(encoding="utf-8")
    assert "private val ui by lazy { CourtUi(this) }" in activity
    assert "val statusText=text(status(),13f,muted)" in activity
    assert "val bar=ui.status(statusText)" in activity
    assert "ui.style(this,role)" in activity
    assert "CourtUi.Action.PRIMARY" in activity and "CourtUi.Action.DANGER" in activity
    assert "button(name,CourtUi.Action.TAB)" in activity and "b.isSelected=tab==index" in activity
    assert activity.count("ui.field(this)")==3
    assert "minimumWidth=dp(350)" in activity and "isFillViewport=true" in activity
