"""Executed on the host: palette contrast, licensed font identity and menu wiring.
Native device layout and interactions are a separate instrumented acceptance test.
"""
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "android/personal/src/main"
BASE = APP / "java/ru/danchenko/courtmonitor/personal"


def read(name):
    return (BASE / name).read_text(encoding="utf-8")


def luminance(color):
    values = [int(color[i:i+2],16)/255 for i in (0,2,4)]
    values = [v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4 for v in values]
    return sum(a*b for a,b in zip(values,(0.2126,0.7152,0.0722)))


def contrast(a,b):
    lo,hi=sorted((luminance(a),luminance(b)))
    return (hi+0.05)/(lo+0.05)


def test_fluent_aa_contrast_and_semantic_roles():
    ui=read("CourtUi.kt")
    for color in ("F6F7FA","FFFFFF","252A34","59616E","5B3980","A65D08","9D2428"):
        assert "0x"+color in ui
    for foreground,background in (("252A34","F6F7FA"),("252A34","FFFFFF"),
        ("59616E","FFFFFF"),("59616E","F0F2F6"),("5B3980","FFFFFF"),
        ("FFFFFF","5B3980"),("5B3980","EFE9F6"),("A65D08","FFFFFF"),
        ("9D2428","FFFFFF"),("626873","E8EBF0")):
        assert contrast(foreground,background)>=4.5,(foreground,background,contrast(foreground,background))
    assert contrast("8992A0","FFFFFF")>=3.0
    assert "Action.DANGER->danger" in ui and "Action.PRIMARY->primary" in ui
    assert "minHeight=dp(48);minimumHeight=dp(48)" in ui
    assert "PopupMenu(context,anchor)" in ui and "setGroupCheckable" in ui


def glyphs(ttf):
    # TrueType Unicode cmap formats 4 and 12; verify license-bundled Cyrillic.
    data=ttf.read_bytes();u16=lambda p:struct.unpack_from(">H",data,p)[0];u32=lambda p:struct.unpack_from(">I",data,p)[0]
    count=u16(4)
    cmap=next(u32(12+16*i+8) for i in range(count) if data[12+16*i:16+16*i]==b"cmap")
    found=set()
    for i in range(u16(cmap+2)):
        off=cmap+u32(cmap+4+8*i+4);fmt=u16(off)
        if fmt==12:
            for j in range(u32(off+12)):
                a,b,g=struct.unpack_from(">III",data,off+16+12*j)
                found.update(c for c in range(max(a,0x400),min(b,0x4FF)+1) if g+c-a)
                if a<=0x2116<=b and g+0x2116-a:found.add(0x2116)
        elif fmt==4:
            n=u16(off+6)//2;end=off+14;start=end+2*n+2;delta=start+2*n;ro=delta+2*n
            for j in range(n):
                a,b=u16(start+2*j),u16(end+2*j);d=u16(delta+2*j);o=u16(ro+2*j)
                for c in set(range(max(a,0x400),min(b,0x4FF)+1))|({0x2116} if a<=0x2116<=b else set()):
                    if o==0:g=(c+d)&0xffff
                    else:
                        value=u16(ro+2*j+o+2*(c-a));g=((value+d)&0xffff) if value else 0
                    if g:found.add(c)
    return found


def test_exact_inter_files_and_cyrillic():
    for source,dest in (("Inter-Regular.ttf","inter_regular.ttf"),("Inter-Medium.ttf","inter_medium.ttf"),("Inter-SemiBold.ttf","inter_semibold.ttf")):
        font=APP/"res/font"/dest
        assert font.read_bytes()==(ROOT/"assets/fonts"/source).read_bytes()
        required=set(range(0x410,0x450))|{0x401,0x451,0x2116}
        assert required<=glyphs(font)
    assert (APP/"res/raw/inter_ofl.txt").read_bytes()==(ROOT/"assets/fonts/Inter-OFL.txt").read_bytes()


def test_default_is_explicit_light_and_menu_keeps_actions():
    appearance=read("CourtAppearance.kt");activity=read("PersonalActivity.kt")
    assert 'getString(KEY,FLUENT_LIGHT.name)' in appearance and 'getOrDefault(FLUENT_LIGHT)' in appearance
    assert 'LEGACY_LIGHT' in appearance and 'LEGACY_DARK' in appearance and 'LEGACY_SYSTEM' in appearance
    assert activity.index('setTheme(appearance.theme(this))')<activity.index('super.onCreate(savedInstanceState)')
    assert 'setBackgroundColor(ui.header)' in activity and 'ui.headerInk' in activity
    assert 'CourtAppearance.write(this,selected);recreate()' in activity
    assert 'ui.menu(modeButton,AgendaMode.values().map' in activity
    registry=read("LocalRegistryPanel.kt");calendar=read("PersonalCalendarPanel.kt")
    assert 'CourtUi.MenuOption(1,"Обновить реестр")' in registry and 'CourtUi.MenuOption(2,"Сверить импорт с ПК"' in registry
    assert 'button("Добавить дело"' in registry and 'button("Импорт с ПК"' in registry and 'button("Архив"' in registry
    assert 'ui.menu(modeButton,modes.map' in calendar
    assert 'CourtUi.MenuOption(1,"Сегодня")' in calendar and 'CourtUi.MenuOption(2,"Обновить"' in calendar
    assert 'button("Добавить",CourtUi.Action.PRIMARY)' in calendar
    assert 'minimumHeight=if(r.record!=null || r.importedCase!=null || r.localEntry!=null)dp(48)' in calendar
