"""Заполнение форм личного кабинета mos-gorsud.ru: раскрывающиеся списки vue-select, ввод текста, файлы, отметки.
Проверка — на упрощённой копии формы «Подать ходатайство» / «Подать документ» в браузере без окна."""
import http.server
import threading
from pathlib import Path

import pytest

from courtmon import mosforms as F

VSELECT_JS = r"""
function vselect(wrapper, options, onpick) {
  const toggle = wrapper.querySelector('.vs__dropdown-toggle'), list = wrapper.querySelector('ul');
  toggle.addEventListener('mousedown', e => {
    if (wrapper.classList.contains('disabled')) return;
    list.innerHTML = options.map(o => '<li class="vs__dropdown-option">' + o + '</li>').join('');
    list.style.display = 'block';
    list.querySelectorAll('li').forEach(li => li.addEventListener('click', () => {
      let s = wrapper.querySelector('.vs__selected');
      if (!s) { s = document.createElement('span'); s.className = 'vs__selected'; toggle.querySelector('.vs__selected-options').prepend(s); }
      s.textContent = li.textContent; list.innerHTML = ''; list.style.display = 'none'; if (onpick) onpick(li.textContent);
    }));
  });
}
"""


def vs(label, extra=""):
    return (f'<div class="fild_wrapper {extra}"><label>{label} <span class="star">*</span></label><div class="select_wrap">'
            '<div class="v-select"><div class="vs__dropdown-toggle"><div class="vs__selected-options">'
            '<input class="vs__search" readonly type="search"></div></div><ul role="listbox" style="display:none"></ul></div></div></div>')


ACCESS = f"""<html><body><a href="/lk/logout">Выход</a>
<h2>Ходатайство</h2>{vs('Суд, в котором рассматривается судебное дело')}{vs('Производство', 'disabled')}
<div class="fild_wrapper"><label for="f41">Номер дела, к материалам которого нужен доступ *</label><input id="f41" type="text"></div>
{vs('Статус участника')}
<h3>1. Ходатайство об ознакомлении с материалами судебного дела (в свободной форме) *</h3>
<div class="fild_wrapper"><label for="t1">Название документа *</label><input id="t1" type="text"></div>
<div class="fild_wrapper"><label for="t2">Количество страниц *</label><input id="t2" type="text"></div>
<input type="file" id="file1">
<h3>2. Документы, подтверждающие Ваше участие в судебном деле</h3><input type="file" id="file2">
<input type="checkbox" id="confidential"><label for="confidential">Я согласен защищать</label>
<input type="checkbox" id="materialOverview"><label for="materialOverview">Я согласен, что</label>
<script>{VSELECT_JS}
  const w = document.querySelectorAll('.fild_wrapper');
  window.picked = {{}}; window.files = {{}};
  vselect(w[0], ['Бабушкинский районный суд', 'Бутырский районный суд', 'Московский городской суд'],
          () => document.querySelectorAll('.fild_wrapper')[1].classList.remove('disabled'));
  vselect(w[1], ['Административное (КАС РФ)', 'Гражданское (ГПК РФ)', 'Уголовное (УПК РФ)']);
  vselect(w[3], ['Истец', 'Ответчик', 'Представитель']);
  for (const id of ['file1', 'file2']) document.getElementById(id).addEventListener('change', e => {{
    (window.files[id] = window.files[id] || []).push(e.target.files[0].name); }});
</script></body></html>"""

DOCS = f"""<html><body><a href="/lk/logout">Выход</a>
{vs('Суд')}{vs('Производство', 'disabled')}
<h2>Способ обращения</h2><div class="radiobox"><span class="radiobox__button" onclick="document.getElementById('rep').style.display='block'">Лично</span>
<span class="radiobox__button" onclick="document.getElementById('rep').style.display='block'">Я являюсь представителем</span></div>
<div id="rep" style="display:none"><h3>Документ, подтверждающий полномочия представителя *</h3><input type="file" id="auth"></div>
<h2>Заявители</h2>{vs('Тип субъекта')}
<div class="fild_wrapper"><label for="l">Фамилия *</label><input id="l" type="text"></div>
<div class="fild_wrapper"><label for="f">Имя *</label><input id="f" type="text"></div>
<div class="fild_wrapper"><label for="m">Отчество</label><input id="m" type="text"></div>
<h2>Электронный документ</h2>{vs('Тип документа')}
<h3>Суть заявления *</h3><input type="file" id="main"><h3>Приложения к заявлению</h3><input type="file" id="att">
<h3>Квитанция об оплате госпошлины</h3><input type="file" id="rec">
<input type="checkbox" id="freePayment"><label for="freePayment">Заявитель освобожден</label>
<script>{VSELECT_JS}
  const w = document.querySelectorAll('.fild_wrapper'); window.files = {{}};
  vselect(w[0], ['Бабушкинский районный суд', 'Московский городской суд'], () => w[1].classList.remove('disabled'));
  vselect(w[1], ['Гражданское (ГПК РФ)', 'Уголовное (УПК РФ)']);
  vselect(w[2], ['Физическое лицо', 'Юридическое лицо']);
  vselect(w[6], ['Апелляционная жалоба', 'Ходатайство (заявление)', 'Частная жалоба']);
  for (const id of ['auth', 'main', 'att', 'rec']) document.getElementById(id).addEventListener('change', e => {{
    (window.files[id] = window.files[id] || []).push(e.target.files[0].name); }});
</script></body></html>"""


@pytest.fixture()
def site():
    pages = {"/lk/access/add": ACCESS, "/lk/docs/add": DOCS}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = pages.get(self.path, "<html><body>нет</body></html>").encode("utf-8")
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _pdf(path, pages=2):
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=100, height=100)
    with open(path, "wb") as f:
        w.write(f)
    return path


def test_fill_access(site, browser, tmp_path, monkeypatch):
    monkeypatch.setattr(F, "work_dir", lambda: tmp_path / "copies")
    petition = _pdf(tmp_path / "Ходатайство.pdf", 3)
    power = _pdf(tmp_path / "Доверенность.pdf", 2)
    rep = F.fill_access(browser.port, {"court": "Бутырский", "process": "Гражданское", "number": "02-6633/2025",
                                  "status": "Представитель", "file": str(petition), "authority": [str(power)]},
                        url=site + "/lk/access/add")
    assert not [x for x in rep if x.startswith("!") and "проверьте" not in x], rep
    with browser.tab(site, site + "/lk/access/add") as t:
        sel = t.eval("Array.from(document.querySelectorAll('.vs__selected')).map(s => s.textContent)")
        assert sel == ["Бутырский районный суд", "Гражданское (ГПК РФ)", "Представитель"]
        assert t.eval("document.getElementById('f41').value") == "02-6633/2025"
        assert t.eval("document.getElementById('t2').value") == "3"
        assert t.eval("window.files") == {"file1": ["Ходатайство (3 л.).pdf"], "file2": ["Доверенность (2 л.).pdf"]}
        assert t.eval("document.getElementById('confidential').checked && document.getElementById('materialOverview').checked")


def test_fill_document(site, browser, tmp_path, monkeypatch):
    monkeypatch.setattr(F, "work_dir", lambda: tmp_path / "copies")
    power = _pdf(tmp_path / "Доверенность (2 л.).pdf", 2)
    main = _pdf(tmp_path / "Жалоба.pdf", 5)
    rep = F.fill_document_step1(browser.port, {"court": "Бабушкинский районный суд", "process": "Гражданское (ГПК РФ)",
                                          "representative": True, "authority": [str(power)], "applicant_type": "Физическое лицо",
                                          "last": "Иванов", "first": "Иван", "middle": "Иванович"}, url=site + "/lk/docs/add")
    assert not [x for x in rep if x.startswith("!") and "дополните" not in x], rep
    rep2 = F.fill_document_step2(browser.port, {"doc_type": "Апелляционная жалоба", "main": str(main), "free": True},
                                 url=site + "/lk/docs/add")
    assert not [x for x in rep2 if x.startswith("!") and "Другие участники" not in x], rep2
    with browser.tab(site, site + "/lk/docs/add") as t:
        sel = t.eval("Array.from(document.querySelectorAll('.vs__selected')).map(s => s.textContent)")
        assert sel == ["Бабушкинский районный суд", "Гражданское (ГПК РФ)", "Физическое лицо", "Апелляционная жалоба"]
        assert [t.eval(f"document.getElementById('{i}').value") for i in "lfm"] == ["Иванов", "Иван", "Иванович"]
        assert t.eval("window.files") == {"auth": ["Доверенность (2 л.).pdf"], "main": ["Жалоба (5 л.).pdf"]}
        assert t.eval("document.getElementById('freePayment').checked")


def test_best_option_and_pages(tmp_path):
    opts = ["Административное (КАС РФ)", "Гражданское (ГПК РФ)", "Уголовное (УПК РФ)"]
    assert F._best(opts, "гражданское") == 1 and F._best(opts, "Уголовное (УПК РФ)") == 2 and F._best(opts, "нет") == -1
    p = _pdf(tmp_path / "Акт.pdf", 4)
    assert F.pages_of(p) == 4
    assert Path(F.with_pages([str(p)], tmp_path / "c")[0]).name == "Акт (4 л.).pdf"
