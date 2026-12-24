"""Публичная демоверсия веб-версии: поднимается, отдаёт страницу с демо-делами и пометкой «Пример»,
не обращается к настоящей базе court_monitor.db и к судам."""
import json
import socket
import time
import urllib.request

import pytest

from courtmon import webdemo


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    # рабочая папка - пустая временная; если демо обратится к базе, файл появится и тест это заметит
    monkeypatch.setenv("COURTMON_HOME", str(tmp_path))

    # жёсткая гарантия: демо не должно создавать подключение к базе данных
    import courtmon.db as dbmod

    def _boom(*a, **k):
        raise AssertionError("демо обратилось к настоящей базе данных")

    monkeypatch.setattr(dbmod.Database, "__init__", _boom)

    port = _free_port()
    httpd, th = webdemo.start_background(port=port)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/ping", timeout=1).read()
            break
        except Exception:  # noqa
            time.sleep(0.05)
    yield {"base": f"http://127.0.0.1:{port}", "tmp": tmp_path}
    httpd.shutdown()


def _get(base, path):
    return urllib.request.urlopen(base + path, timeout=10).read().decode("utf-8")


def _post(base, action, data=None):
    r = urllib.request.urlopen(urllib.request.Request(
        base + "/api/" + action, data=json.dumps(data or {}).encode(),
        headers={"Content-Type": "application/json"}), timeout=10)
    return json.loads(r.read())


def test_demo_page_has_mark_and_contact_notice(demo):
    page = _get(demo["base"], "/")
    assert "Пример" in page                       # пометка демонстрационных данных
    assert webdemo.MARK in page
    assert webdemo.DEMO_CONTACT_NOTICE in page   # only an inactive notice
    assert "Заказать у разработчика" not in page and "mailto:" not in page
    assert "demobar" in page


def test_demo_cases_list(demo):
    r = _post(demo["base"], "cases")
    assert r["total"] >= 3
    names = " ".join(c["client"] for c in r["cases"])
    assert "(пример)" in names                     # данные явно демонстрационные
    cats = {_post(demo["base"], "case", {"id": c["case_id"]})["category"] for c in r["cases"]}
    # есть банкротное, трудовое (гражданское) и арбитражное исковое дело
    assert any("Банкрот" in x for x in cats)
    assert any("ГПК" in x for x in cats)
    assert any("АПК" in x and "Банкрот" not in x for x in cats)


def test_demo_bankruptcy_has_subdisputes(demo):
    c = _post(demo["base"], "case", {"id": 101})
    assert len(c["chain"]) >= 3                     # основное дело + обособленные споры
    assert any("Обособленный" in x["instance"] for x in c["chain"])


def test_demo_overview_and_sections(demo):
    ov = _post(demo["base"], "overview")
    assert ov["cases_total"] >= 3
    assert ov["hearings"] and ov["deadlines"]
    for action in ("changes", "deadlines", "writs", "plan", "gas", "moslk", "stale",
                   "overview_program", "case_sums", "case_parties", "case_files",
                   "case_brief", "case_contacts"):
        _post(demo["base"], action, {"id": 201})


def test_demo_forms_do_not_persist(demo):
    before = _post(demo["base"], "case", {"id": 201})
    _post(demo["base"], "add_note", {"id": 201, "text": "проверка демо"})
    _post(demo["base"], "update_case", {"id": 201, "fields": {"client": "Изменено"}})
    after = _post(demo["base"], "case", {"id": 201})
    assert after["client"] == before["client"]      # изменения посетителя не копятся
    assert after["notes"] == before["notes"]


def test_demo_does_not_touch_real_db(demo):
    # несколько запросов
    _post(demo["base"], "overview")
    _post(demo["base"], "cases")
    _post(demo["base"], "case", {"id": 101})
    # настоящая база в рабочей папке не создана (демо не обращается к court_monitor.db)
    assert not (demo["tmp"] / "court_monitor.db").exists()
