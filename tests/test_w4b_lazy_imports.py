"""W4-B: ленивые импорты в интеграциях (план 2.3, Н4, Н15, раздел 7.2).

1. Импорт модулей consultant, casefiles, docgen, export, dossier в отдельном процессе без preload не загружает тяжёлые
   библиотеки (проверка по sys.modules).
2. Компилятор .proto (grpc_tools.protoc) загружается только при отсутствии или устаревании кеша consultpb.protoset;
   пользовательские файлы .proto по-прежнему поддерживаются (в том числе с иными именами и импортами).
3. Функции, в которые перенесены импорты, работают (первый вызов)."""
import json
import os
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("consultant", "casefiles", "docgen", "export", "dossier")
HEAVY = ("pypdf", "docx", "openpyxl", "bs4", "lxml", "requests", "urllib3", "cryptography", "grpc", "grpc_tools",
         "google.protobuf", "PySide6", "websocket", "courtmon.monitor")


def _run(code, tmp_path):
    env = dict(os.environ, COURTMON_HOME=str(tmp_path / "home"), COURTMON_NO_PRELOAD="1", QT_QPA_PLATFORM="offscreen")
    out = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=str(ROOT), env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", MODULES)
def test_module_import_does_not_load_heavy_libraries(name, tmp_path):
    res = _run(f"""
        import json, sys
        sys.path.insert(0, {str(ROOT)!r})
        import courtmon.{name}
        heavy = {HEAVY!r}
        print(json.dumps(sorted(h for h in heavy if any(m == h or m.startswith(h + ".") for m in sys.modules))))
    """, tmp_path)
    assert res == [], f"courtmon.{name} при импорте загружает {res}"


# ---------------------------------------------------------------- КонсультантПлюс: компилятор по требованию (Н4)
COMMON = '''syntax = "proto3";
package ConsultPb;
import "google/protobuf/descriptor.proto";
message AccessRoles { repeated string roles = 1; }
extend google.protobuf.MethodOptions { AccessRoles method_access = 50001; }
'''
SERVICE = '''syntax = "proto3";
package ConsultPb;
import "common.proto";
message Req { string query = 1; }
message Resp { string title = 1; }
service ConsExt {
  rpc QuickSearchExt (Req) returns (stream Resp);
}
'''
# пользовательский файл с произвольным именем: тоже входит в описание (поддержка своих .proto не урезается)
USER = '''syntax = "proto3";
package UserPb;
import "common.proto";
message Ping { string text = 1; }
service Extra {
  rpc Echo (Ping) returns (Ping);
}
'''

PROBE = """
    import json, sys
    sys.path.insert(0, {root!r})
    from pathlib import Path
    from courtmon import consultant as C
    s = C.schema(Path({pdir!r}))
    print(json.dumps({{"protoc": "grpc_tools.protoc" in sys.modules, "grpc_tools": "grpc_tools" in sys.modules,
                      "grpc": "grpc" in sys.modules, "methods": sorted(s.methods)}}))
"""


def _protos(pdir, user=False):
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "common.proto").write_text(COMMON, encoding="utf-8")
    (pdir / "consult_ext_service.proto").write_text(SERVICE, encoding="utf-8")
    if user:
        (pdir / "my_extra.proto").write_text(USER, encoding="utf-8")


def test_protoc_loaded_only_when_cache_missing_or_stale(tmp_path):
    pytest.importorskip("grpc_tools")
    pdir = tmp_path / "КонсультантПлюс"
    _protos(pdir)
    probe = PROBE.format(root=str(ROOT), pdir=str(pdir))

    first = _run(probe, tmp_path)                       # кеша нет: компилятор нужен
    assert first["protoc"] and first["methods"] == ["ConsultPb.ConsExt/QuickSearchExt"]
    assert (pdir / "consultpb.protoset").is_file() and (pdir / "consultpb.protoset.sha256").is_file()

    cached = _run(probe, tmp_path)                      # кеш свежий: ни компилятора, ни grpc_tools, ни grpc
    assert not cached["protoc"] and not cached["grpc_tools"] and not cached["grpc"]
    assert cached["methods"] == first["methods"]

    _protos(pdir, user=True)                            # пользователь добавил свой .proto: кеш устарел
    stale = _run(probe, tmp_path)
    assert stale["protoc"]
    assert stale["methods"] == ["ConsultPb.ConsExt/QuickSearchExt", "UserPb.Extra/Echo"]

    again = _run(probe, tmp_path)                       # пересобранный кеш снова используется без компилятора
    assert not again["protoc"] and again["methods"] == stale["methods"]

    (pdir / "my_extra.proto").write_text(USER.replace("Echo", "Echo2"), encoding="utf-8")   # изменение файла
    changed = _run(probe, tmp_path)
    assert changed["protoc"] and "UserPb.Extra/Echo2" in changed["methods"]

    (pdir / "consultpb.protoset.sha256").write_text("испорчено", encoding="utf-8")         # испорченная отметка
    broken = _run(probe, tmp_path)
    assert broken["protoc"] and broken["methods"] == changed["methods"]


def test_protoc_error_still_reported(tmp_path):
    pytest.importorskip("grpc_tools")
    from courtmon import consultant as C
    pdir = tmp_path / "p"
    pdir.mkdir()
    (pdir / "bad.proto").write_text('syntax = "proto3"; message {', encoding="utf-8")
    with pytest.raises(C.ConsultantError, match="Не удалось разобрать"):
        C.build_protoset(pdir)


# ---------------------------------------------------------------- функции с перенесёнными импортами
def test_docgen_first_call(tmp_path):
    from courtmon import docgen
    path = docgen.save_docx(tmp_path / "a.docx", "В суд\n\nИСКОВОЕ ЗАЯВЛЕНИЕ\nо взыскании\nТекст заявления.")
    import docx
    d = docx.Document(str(path))
    texts = [p.text for p in d.paragraphs]
    assert "ИСКОВОЕ ЗАЯВЛЕНИЕ" in texts and "Текст заявления." in texts
    assert d.sections[0].different_first_page_header_footer


def test_export_first_call(tmp_path):
    from courtmon import export
    from courtmon.db import Database
    db = Database(tmp_path / "t.db")
    db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-1/2026", "client": "Иванов", "monitored": 1})
    path = tmp_path / "реестр.xlsx"
    export.export(db, path)
    import openpyxl
    wb = openpyxl.load_workbook(str(path))
    assert wb.sheetnames == ["Реестр дел", "Ближайшие заседания", "Журнал изменений"]
    ws = wb["Реестр дел"]
    assert ws.cell(row=2, column=2).value == "Иванов" and ws.cell(row=1, column=1).border.left.style == "thin"
    assert ws.cell(row=1, column=1).font.bold and ws.freeze_panes == "A2"


def test_casefiles_first_call(tmp_path):
    from courtmon import casefiles
    h = tmp_path / "a.html"
    h.write_text("<html><body><p>Решение суда</p><script>x()</script></body></html>", encoding="utf-8")
    assert "Решение суда" in casefiles.extract(h)
    d = tmp_path / "b.docx"
    with zipfile.ZipFile(d, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:p><w:r><w:t>Текст docx</w:t></w:r></w:p></w:document>")
    assert casefiles.extract(d) == "Текст docx"
    pypdf = pytest.importorskip("pypdf")
    pdf = tmp_path / "c.pdf"
    w = pypdf.PdfWriter()
    w.add_blank_page(100, 100)
    with open(pdf, "wb") as f:
        w.write(f)
    assert casefiles.extract(pdf) == ""                   # скан без текстового слоя - пустая строка, как раньше


def test_dossier_hearings_and_act_text(tmp_path):
    from courtmon import dossier
    from courtmon.db import Database
    from courtmon.sudrf import Event
    db = Database(tmp_path / "t.db")
    cid = db.save_case({"category": "Гражданское дело (ГПК РФ)", "number": "2-2/2026", "monitored": 1})
    db.add_event(cid, Event("Судебное заседание", "01.03.2026", "10:00", "", ""))
    db.add_event(cid, Event("Передача дела судье", "02.03.2026", "10:00", "", ""))
    assert dossier.last_hearings(db)[cid].strftime("%d.%m.%Y") == "01.03.2026"
    assert dossier.last_hearing(db.events(cid))[1]["name"] == "Судебное заседание"
    act = tmp_path / "акт.html"
    act.write_text("<html><body><p>РЕШЕНИЕ</p><script>x()</script></body></html>", encoding="utf-8")
    assert dossier.act_text(act) == "РЕШЕНИЕ"
