"""Поиск в КонсультантПлюс (courtmon/consultant.py): сборка .proto, вызов gRPC с авторизацией Basic, разбор ответа.

Настоящие файлы .proto КонсультантПлюс передаёт клиенту вместе с логином; здесь — их упрощённый образец по инструкции
КонсультантПлюс (метод ConsultPb.ConsExt/QuickSearchExt, сообщение QuickSearchExtRequest, параметры доступа из
common.proto) и локальный сервер, отвечающий так же, как сервер из примера инструкции (поиск «налоги»)."""
import base64
from concurrent import futures

import pytest

grpc = pytest.importorskip("grpc")
pytest.importorskip("grpc_tools")

from courtmon import consultant as C  # noqa: E402

COMMON = '''syntax = "proto3";
package CommonPb;
import "google/protobuf/descriptor.proto";
message AccessRoles { repeated string allow_roles = 1; }
extend google.protobuf.MethodOptions { AccessRoles method_access = 50001; }
extend google.protobuf.MessageOptions { AccessRoles message_access = 50002; }
'''

SERVICE = '''syntax = "proto3";
package ConsultPb;
import "common.proto";
message DocParLabel { string bank_name = 1; uint32 doc_num = 2; uint32 label = 3; uint32 par_num = 4; }
message Span { uint32 begin_pos = 1; uint32 end_pos = 2; string style = 3; }
message Paragraph { string text = 1; repeated Span spans = 2; }
message Highlight { repeated Paragraph paragraphs = 1; }
message Quote { uint32 start_par = 1; Highlight highlight = 2; }
message HighlightInfo { Highlight title = 1; repeated Quote quotes = 2; }
message FoundDocument { DocParLabel doc_par_label = 1; string title = 2; HighlightInfo highlight_info = 3; }
message QuickSearchExtRequest {
  option (.CommonPb.message_access) = { allow_roles: [ "Grpc_ConsExt" ] };
  string query = 1; bool get_title = 2; bool get_highlight_info = 3; bool get_contents_item = 4; uint32 chunk_size = 100;
}
message QuickSearchExtResponse { repeated FoundDocument documents = 1; }
message PingRequest {}
message PingResponse { string version = 1; }
service ConsExt {
  rpc QuickSearchExt ( QuickSearchExtRequest ) returns ( stream QuickSearchExtResponse ) {
    option (.CommonPb.method_access) = { allow_roles: [ "Grpc_ConsExt" ] };
  }
  rpc Ping ( PingRequest ) returns ( PingResponse );
}
'''

TITLE = ('"Налоговый кодекс Российской Федерации (часть первая)" от 31.07.1998 N 146-ФЗ\n'
         '(ред. от 29.11.2024, с изм. от 21.01.2025)\n(с изм. и доп., вступ. в силу с 05.02.2025)')
Q1 = ("1. Под налогом понимается обязательный, индивидуально безвозмездный платеж, взимаемый с организаций и "
      "физических лиц")
Q2 = "1. В Российской Федерации устанавливаются следующие виды налогов и сборов: федеральные, региональные и местные."
LOGIN, PASSWORD = "user", "пароль"


def _doc(num, par, title, quotes):
    return {"doc_par_label": {"bank_name": "LAW", "doc_num": num, "label": 100077, "par_num": par}, "title": title,
            "highlight_info": {
                "title": {"paragraphs": [{"text": title, "spans": [{"end_pos": 77, "style": "DOCNAME_HIGHLIGHTED"},
                                                                    {"begin_pos": 1, "end_pos": 10}]}]},
                "quotes": [{"start_par": p, "highlight": {"paragraphs": [{"text": t, "spans": [{"begin_pos": b,
                                                                                              "end_pos": e}]}]}}
                           for p, t, b, e in quotes]}}


@pytest.fixture()
def server(tmp_path):
    pdir = tmp_path / "КонсультантПлюс"
    pdir.mkdir()
    (pdir / "common.proto").write_text(COMMON, encoding="utf-8")
    (pdir / "consult_ext_service.proto").write_text(SERVICE, encoding="utf-8")
    sch = C.schema(pdir)
    Req = sch.message_class("ConsultPb.QuickSearchExtRequest")
    Resp = sch.message_class("ConsultPb.QuickSearchExtResponse")
    PReq, PResp = sch.message_class("ConsultPb.PingRequest"), sch.message_class("ConsultPb.PingResponse")
    from google.protobuf import json_format
    seen = {}

    def authorized(ctx):
        md = dict(ctx.invocation_metadata())
        seen["auth"] = md.get("authorization")
        want = "Basic " + base64.b64encode(f"{LOGIN}:{PASSWORD}".encode()).decode()
        if md.get("authorization") != want:
            ctx.abort(grpc.StatusCode.UNAUTHENTICATED, "bad credentials")

    def quick(req, ctx):
        authorized(ctx)
        seen["req"] = json_format.MessageToDict(req, preserving_proto_field_name=True)
        docs = [_doc(483130, 418, TITLE, [(418, Q1, 7, 14), (738, Q2, 57, 64)])]
        docs += [_doc(1000 + i, i, f"Документ {i}\n(ред. от 01.01.2025)", [(i, "налоги и сборы", 0, 6)])
                 for i in range(1, 30)]
        size = req.chunk_size or 10
        for i in range(0, len(docs), size):
            yield json_format.ParseDict({"documents": docs[i:i + size]}, Resp())

    def ping(req, ctx):
        authorized(ctx)
        return PResp(version="test")

    srv = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    srv.add_generic_rpc_handlers((grpc.method_handlers_generic_handler("ConsultPb.ConsExt", {
        "QuickSearchExt": grpc.unary_stream_rpc_method_handler(quick, request_deserializer=Req.FromString,
                                                               response_serializer=Resp.SerializeToString),
        "Ping": grpc.unary_unary_rpc_method_handler(ping, request_deserializer=PReq.FromString,
                                                    response_serializer=PResp.SerializeToString)}),))
    port = srv.add_insecure_port("127.0.0.1:0")
    srv.start()
    cfg = C.Settings(login=LOGIN, password=PASSWORD, host=f"http://127.0.0.1:{port}", proto_dir=pdir)
    yield cfg, seen
    srv.stop(0)


def test_methods_from_proto(server):
    cfg, _ = server
    ms = {m["method"]: m for m in C.methods(cfg)}
    assert C.SEARCH_METHOD in ms and ms[C.SEARCH_METHOD]["stream"] is True
    fields = {f["name"] for f in ms[C.SEARCH_METHOD]["request_fields"]}
    assert {"query", "get_title", "get_highlight_info", "get_contents_item", "chunk_size"} <= fields
    assert (cfg.proto_dir / "consultpb.protoset").is_file()        # описание собрано и закешировано


def test_search_parses_sample(server):
    cfg, seen = server
    docs = C.search(cfg, "налоги", limit=5)
    assert len(docs) == 5
    assert seen["req"]["query"] == "налоги" and seen["req"]["get_title"] and seen["req"]["get_highlight_info"]
    assert seen["auth"].startswith("Basic ")
    d = docs[0]
    assert d.bank == "LAW" and d.num == 483130 and d.par == 418 and d.label == 100077
    assert d.name.startswith('"Налоговый кодекс Российской Федерации (часть первая)"')
    assert "ред. от 29.11.2024" in d.edition
    assert d.link == "https://login.consultant.ru/link/?req=doc&base=LAW&n=483130&dst=100077"
    assert [q.par for q in d.quotes] == [418, 738]
    q = d.quotes[0]
    assert q.text[q.marks[0][0]:q.marks[0][1]] == "налогом"
    q2 = d.quotes[1]
    assert q2.text[q2.marks[0][0]:q2.marks[0][1]] == "налогов"
    assert C.citation(d).endswith("// СПС КонсультантПлюс")


def test_search_limit_across_stream(server):
    cfg, _ = server
    docs = C.search(cfg, "налоги", limit=25)
    assert len(docs) == 25 and len({(x.num, x.par) for x in docs}) == 25


def test_wrong_password(server):
    cfg, _ = server
    cfg.password = "не тот"
    with pytest.raises(C.ConsultantError, match="логин или пароль"):
        C.search(cfg, "налоги")


def test_unary_call_and_short_names(server):
    cfg, _ = server
    assert C.call(cfg, "Ping", {}) == [{"version": "test"}]
    assert C.call(cfg, "ConsultPb.ConsExt.Ping") == [{"version": "test"}]
    with pytest.raises(C.ConsultantError, match="не найден"):
        C.call(cfg, "NoSuchMethod")
    with pytest.raises(C.ConsultantError, match="неверные поля"):
        C.call(cfg, "QuickSearchExt", {"no_such_field": 1})


def test_not_configured(tmp_path):
    with pytest.raises(C.ConsultantError, match="логин и пароль"):
        C.search(C.Settings(proto_dir=tmp_path), "налоги")
    with pytest.raises(C.ConsultantError, match="Не найдены файлы"):
        C.search(C.Settings(login="a", password="b", proto_dir=tmp_path), "налоги")
    assert "не найдены" in C.proto_state(tmp_path)


def test_install_protos(tmp_path):
    src = tmp_path / "Загрузки"
    src.mkdir()
    (src / "common.proto").write_text(COMMON, encoding="utf-8")
    (src / "consult_ext_service.proto").write_text(SERVICE, encoding="utf-8")
    (src / "readme.txt").write_text("x")
    dest = tmp_path / "dest"
    names = C.install_protos(list(src.iterdir()), dest)
    assert sorted(names) == ["common.proto", "consult_ext_service.proto"]
    assert C.proto_state(dest).startswith("файлы на месте")


def test_mcp_tools(server, monkeypatch):
    from courtmon import mcp_server as M
    cfg, _ = server
    monkeypatch.setattr(C, "settings", lambda db: cfg)
    out = M.HANDLERS["consultant_search"](None, {"query": "налоги", "limit": 3})
    assert out["found"] == 3 and out["documents"][0]["doc_num"] == 483130
    assert out["documents"][0]["quotes"][0]["text"].startswith("1. Под налогом")
    ms = M.HANDLERS["consultant_methods"](None, {})
    assert any(m["method"] == C.SEARCH_METHOD for m in ms["methods"])
    r = M.HANDLERS["consultant_call"](None, {"method": "Ping", "request": {}})
    assert r["responses"] == [{"version": "test"}]


def test_bot_text(server, monkeypatch):
    from courtmon import bot_consultant as B
    cfg, _ = server
    monkeypatch.setattr(C, "settings", lambda db: cfg)
    text = B.search_text(None, "налоги")
    assert "Налоговый кодекс" in text and "<b>налогом</b>" in text and "login.consultant.ru" in text
    assert "Ответьте" in B.search_text(None, "")


def test_window(server, monkeypatch, tmp_path):
    import os
    import time
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from courtmon import ui_consultant as U
    cfg, _ = server
    monkeypatch.setattr(C, "settings", lambda db: cfg)
    w = U.ConsultantWindow(None)
    w.query.setText("налоги"); w.limit.setValue(3); w.run()
    t0 = time.time()
    while not w.docs and time.time() - t0 < 20:
        app.processEvents(); time.sleep(0.02)
    assert w.table.rowCount() == 3 and "Налоговый кодекс" in w.table.item(0, 1).text()
    assert "налогом" in w.view.toPlainText() and "параграф 418" in w.view.toPlainText()
    w.copy_citation()
    assert QApplication.clipboard().text().endswith("// СПС КонсультантПлюс")
    w.close()
