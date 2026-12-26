"""Static contract for first-install UX. Does not compile or run Inno Setup."""
from pathlib import Path


SOURCE=Path(__file__).resolve().parents[1]/"installer"/"CourtMonitor.iss"


def _source():
    return SOURCE.read_text(encoding="utf-8-sig")


def _prepare_block():
    text=_source()
    return text.split("function CommercialFileAttributes",1)[1].split("procedure CurStepChanged",1)[0]


def test_commercial_existing_shape_only_metadata():
    block=_prepare_block()
    for path in ("current","CourtMonitor.exe","versions","trusted-packages","previous"):
        assert "'{app}\\"+path+"'" in block
    assert "(Attr <> $FFFFFFFF) and ((Attr and $410) = 0)" in block
    assert "(Attr <> $FFFFFFFF) and ((Attr and $410) = $10)" in block
    # Structural hint only: no pointer reads, executable launch, or data writes.
    for forbidden in ("LoadStringFromFile","Exec(","DeleteFile(","DelTree(","RenameFile(",
                      "MoveFileEx(","SaveStringToFile","WritePointer(","CreateDir("):
        assert forbidden not in block
    assert "not a signed-history or publisher validation" in block


def test_commercial_first_install_guard_remains_closed():
    block=_prepare_block()
    assert "CompareText(ExpandConstant('{app}'), ExpandConstant('{localappdata}\\{#MyAppRoot}')) <> 0" in block
    assert "((Attr and $400) <> 0)" in block
    for marker in ("current","previous","CourtMonitor.exe","versions","trusted-packages"):
        assert "(CommercialFileAttributes(ExpandConstant('{app}\\"+marker+"')) <> $FFFFFFFF)" in block
    assert "if CommercialExistingShape() then" in block
    existing,partial=block.split("if CommercialExistingShape() then",1)[1].split("else",1)
    assert "Result := 'Коммерческая версия уже установлена." in existing
    assert "Проверить обновления." in existing
    assert "Если программа не открывается" in existing
    assert "Result := 'Обнаружены признаки неполной или неподтверждённой коммерческой установки." in partial
    assert "Не удаляйте рабочую папку или файлы программы" in partial
    assert "Result := ''" not in existing+partial


def test_uninstall_does_not_remove_profile_selection_or_data():
    text=_source()
    section=text.split("\n[UninstallDelete]\n",1)[1].split("\n[Code]\n",1)[0]
    assert "home.txt" not in section and "court_monitor.db" not in section
    assert 'Type: filesandordirs; Name: "{app}"' not in section
    assert 'Type: filesandordirs; Name: "{app}\\versions"' in section
    assert 'Type: filesandordirs; Name: "{app}\\trusted-packages"' in section
    assert '--before-uninstall' in text
