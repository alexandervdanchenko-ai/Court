"""Заполнение форм личного кабинета mos-gorsud.ru в окне браузера программы:
- «Подать ходатайство» (доступ к материалам судебного дела);
- «Подать документ» (подача процессуальных документов в электронном виде): шаг 1 — суд, производство, способ
  обращения «Я являюсь представителем», документ о полномочиях (и диплом — для Московского городского суда),
  тип и ФИО заявителя; шаг «Электронный документ» — тип документа, файлы, освобождение от госпошлины.

Программа только заполняет форму; проверку и нажатие «Подать ходатайство» / «Подать документ» выполняете вы.
Разметка проверена на страницах от 28.09.2026: раскрывающиеся списки — компонент vue-select
(.fild_wrapper > label + .v-select), способ обращения — .radiobox__button, файлы — input[type=file] после заголовка
раздела (h3). Порядок подачи (руководства пользователя портала, версии 1.5 и 1.7): в именах файлов должно
содержаться количество страниц — программа при необходимости дописывает его в имя копии файла.
"""
import json
import re
import shutil
import time
from pathlib import Path

from . import mosgorsud as MG

DOCS_ADD = MG.BASE + "/lk/docs/add"
ACCESS_ADD = MG.BASE + "/lk/access/add"
PROCESSES = ["Гражданское (ГПК РФ)", "Административное (КАС РФ)", "Уголовное (УПК РФ)",
             "Об административном правонарушении (КоАП РФ)"]
CATEGORY_PROCESS = {"Гражданское дело (ГПК РФ)": PROCESSES[0], "Административное дело (КАС РФ)": PROCESSES[1],
                    "Уголовное дело (УПК РФ)": PROCESSES[2], "Материал по УПК РФ": PROCESSES[2],
                    "Дело об административном правонарушении (КоАП РФ)": PROCESSES[3]}
# типы документов (руководство пользователя «Подача документов в суд в электронном виде», раздел 4)
DOC_TYPES = {
    PROCESSES[0]: ["Заявление", "Исковое заявление", "Встречное исковое заявление", "Апелляционная жалоба",
                   "Апелляционное представление", "Частная жалоба", "Частное представление",
                   "Замечания на протокол судебного заседания", "Заявление об ускорении рассмотрения дела",
                   "Заявление о выдаче исполнительного листа", "Заявление о вынесении дополнительного решения",
                   "Ходатайство (заявление)", "Возражение на апелляционную жалобу",
                   "Заявление об отказе (отзыве) апелляционной жалобы (представления)",
                   "Заявление об уточнении исковых требований", "Отзыв/возражение на исковое заявление",
                   "Кассационная жалоба", "Ходатайство (заявление) о повторном предъявлении ИД к исполнению",
                   "Заявление в порядке исполнения постановления"],
    PROCESSES[1]: ["Административное исковое заявление", "Апелляционная жалоба", "Частная жалоба", "Ходатайство (заявление)",
                   "Кассационная жалоба", "Ходатайство (заявление) в порядке административного судопроизводства "
                   "(исполнения постановления)"],
    PROCESSES[2]: ["Апелляционная жалоба", "Апелляционное представление", "Замечания на протокол судебного заседания",
                   "Заявление об ускорении рассмотрения дела", "Заявление о выдаче исполнительного листа",
                   "Ходатайство (заявление)", "Возражение на апелляционную жалобу",
                   "Заявление об отказе (отзыве) апелляционной жалобы (представления)",
                   "Жалоба по уголовному делу (в порядке ст. 125 УПК РФ)", "Кассационная жалоба"],
    PROCESSES[3]: ["Жалоба на постановление об административном правонарушении",
                   "Жалоба на решение, вынесенное по жалобе на постановление об административном правонарушении"],
}
# нужна квитанция об оплате госпошлины (либо отметка об освобождении)
FEE_TYPES = {"Заявление", "Исковое заявление", "Встречное исковое заявление", "Апелляционная жалоба",
             "Частная жалоба", "Кассационная жалоба", "Административное исковое заявление"}

JS_LIB = r"""
window.__cm = window.__cm || {};
__cm.norm = s => (s || '').replace(/[* ]/g, ' ').replace(/ё/g, 'е').replace(/Ё/g, 'Е').replace(/\s+/g, ' ').trim().toLowerCase();
__cm.visible = el => !!el && el.offsetParent !== null;
__cm.scope = (heading) => {
  if (!heading) return document;
  const h = Array.from(document.querySelectorAll('h2, h3')).find(x => __cm.visible(x) && __cm.norm(x.textContent).startsWith(__cm.norm(heading)));
  return h ? {h} : null;
};
__cm.after = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
__cm.field = (label, nth, heading) => {
  const sc = __cm.scope(heading);
  if (!sc) return null;
  const all = Array.from(document.querySelectorAll('.fild_wrapper')).filter(w => {
    const l = w.querySelector('label');
    return l && __cm.visible(w) && __cm.norm(l.textContent).startsWith(__cm.norm(label)) && (!sc.h || __cm.after(sc.h, w));
  });
  return all[nth || 0] || null;
};
__cm.center = el => { el.scrollIntoView({block: 'center'}); const r = el.getBoundingClientRect();
  return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height}; };
"""


# ---------- действия как у человека ----------
def _lib(tab):
    tab.eval(JS_LIB + ";true")


def mouse_click(tab, x, y):
    for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
        tab.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1 if kind != "mouseMoved" else 0)


def click_js(tab, element_js):
    """Щелчок мышью по элементу, который возвращает выражение JavaScript (элемент прокручивается в видимую область)."""
    _lib(tab)
    pos = tab.eval(f"(() => {{ const el = {element_js}; return el ? __cm.center(el) : null; }})()")
    if not pos or not pos.get("w"):
        return False
    mouse_click(tab, pos["x"], pos["y"])
    return True


def select(tab, label, value, nth=0, heading=None, wait=6):
    """Выбор значения в раскрывающемся списке vue-select по подписи поля. Возвращает выбранный текст или ''."""
    _lib(tab)
    fld = f"__cm.field({json.dumps(label)}, {nth}, {json.dumps(heading)})"
    if not _norm(value) or not tab.eval(f"!!{fld}"):
        return ""
    current = tab.eval(f"(() => {{ const w = {fld}; if (!w) return ''; const all = w.querySelectorAll('.vs__selected');"
                       " return all.length === 1 ? all[0].textContent.trim() : ''; })()")
    if current and _match(current, value):
        return current
    if not click_js(tab, f"{fld}.querySelector('.vs__dropdown-toggle')"):
        return ""
    searchable = tab.eval(f"(() => {{ const i = {fld}.querySelector('input.vs__search'); return !!i && !i.readOnly; }})()")
    if searchable:
        tab.call("Input.insertText", text=value)
    t0 = time.time()
    opts = []
    while time.time() - t0 < wait:
        opts = tab.eval(f"Array.from({fld}.querySelectorAll('li.vs__dropdown-option, ul[role=listbox] li'))"
                        ".map(li => li.textContent.replace(/\\s+/g, ' ').trim())") or []
        if opts:
            break
        time.sleep(0.3)
    idx = _best(opts, value)
    if idx < 0:
        tab.call("Input.dispatchKeyEvent", type="keyDown", key="Escape", code="Escape", windowsVirtualKeyCode=27)
        return ""
    # A dynamic list can change between inspection and clicking. Resolve the
    # exact reviewed label in the current DOM, and reject duplicates.
    expected = opts[idx]
    option = (f"(() => {{ const w = {fld}; if (!w) return null;"
              " const all = Array.from(w.querySelectorAll('li.vs__dropdown-option, ul[role=listbox] li'));"
              " const labels = all.map(li => li.textContent.replace(/\\s+/g, ' ').trim());"
              f" if (JSON.stringify(labels) !== JSON.stringify({json.dumps(opts)})) return null;"
              f" const hits = all.filter((li, i) => __cm.visible(li) && labels[i] === {json.dumps(expected)});"
              " return hits.length === 1 ? hits[0] : null; })()")
    if not click_js(tab, option):
        return ""
    time.sleep(0.4)
    selected = tab.eval(f"(() => {{ const w = {fld}; if (!w) return ''; const all = w.querySelectorAll('.vs__selected');"
                        " return all.length === 1 ? all[0].textContent.trim() : ''; })()") or ""
    return selected if _match(selected, expected) else ""


def _norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("ё", "е").replace("Ё", "Е")).strip().lower()


def _match(a, b):
    return _norm(a) == _norm(b)


def _best(options, value):
    v = _norm(value)
    if not v:
        return -1
    normalized = [_norm(o) for o in options]
    exact = [i for i, o in enumerate(normalized) if o == v]
    if exact:
        return exact[0] if len(exact) == 1 else -1
    # Keep shortened historical labels only when they identify a single
    # whole-word prefix. Never guess from substrings or token containment.
    prefix = [i for i, o in enumerate(normalized) if o.startswith(v + " ")]
    return prefix[0] if len(prefix) == 1 else -1


def fill_text(tab, label, value, nth=0, heading=None):
    """Текст в поле по подписи (ввод «как человек»)."""
    if value in (None, ""):
        return False
    _lib(tab)
    ok = tab.eval(f"(() => {{ const w = __cm.field({json.dumps(label)}, {nth}, {json.dumps(heading)}); "
                  "const e = w && w.querySelector('input:not([type=file]):not([type=checkbox]), textarea'); if (!e) return false;"
                  " e.scrollIntoView({block: 'center'}); e.focus(); if (e.select) e.select(); return true; })()")
    if ok:
        tab.call("Input.insertText", text=str(value))
        tab.eval("(() => { const e = document.activeElement; if (e) { e.dispatchEvent(new Event('change', {bubbles: true}));"
                 " e.blur(); } })()")
    return bool(ok)


def click_text(tab, selector, text):
    _lib(tab)
    return click_js(tab, f"Array.from(document.querySelectorAll({json.dumps(selector)})).find(e => __cm.visible(e) && "
                         f"__cm.norm(e.textContent).startsWith(__cm.norm({json.dumps(text)})))")


def set_checkbox(tab, cid, on=True):
    _lib(tab)
    state = tab.eval(f"(() => {{ const e = document.getElementById({json.dumps(cid)}); return e ? e.checked : null; }})()")
    if state is None:
        return False
    if bool(state) != bool(on):
        label = f"document.querySelector('label[for=\"{cid}\"]') || document.getElementById({json.dumps(cid)})"
        if not click_js(tab, label):
            tab.eval(f"document.getElementById({json.dumps(cid)}).click()")
    return True


def attach(tab, heading, files, nth=0):
    """Файлы в поле выбора файлов, следующее за заголовком раздела (h3/h2), начинающимся с heading."""
    files = [str(Path(f)) for f in files if f and Path(f).exists()]
    if not files:
        return 0
    _lib(tab)
    expr = (f"(() => {{ const sc = __cm.scope({json.dumps(heading)}); if (!sc || !sc.h) return null;"
            " return Array.from(document.querySelectorAll('input[type=file]')).filter(i => __cm.after(sc.h, i))"
            f"[{nth}] || null; }})()")
    r = tab.call("Runtime.evaluate", expression=expr, returnByValue=False)
    oid = (r.get("result") or {}).get("objectId")
    if not oid:
        return 0
    done = 0
    for f in files:          # по одному файлу: компонент формы добавляет каждый выбранный файл в свой список
        tab.call("DOM.setFileInputFiles", files=[f], objectId=oid)      # браузер сам сообщает странице о выборе файла
        done += 1
        time.sleep(0.8)
    return done


# ---------- файлы: количество страниц в имени ----------
def pages_of(path):
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
            return len(PdfReader(str(p)).pages)
        except Exception:  # noqa
            return None
    return None


def with_pages(files, folder: Path):
    """Копии файлов, в именах которых указано количество страниц (если его нет): «Доверенность (2 л.).pdf»."""
    out = []
    folder.mkdir(parents=True, exist_ok=True)
    for f in files:
        p = Path(f)
        if not p.exists():
            continue
        n = pages_of(p)
        if n and not re.search(r"\d+\s*(л\.|лист|стр)", p.stem, re.I):
            target = folder / f"{p.stem} ({n} л.){p.suffix}"
            shutil.copy2(p, target)
            out.append(str(target))
        else:
            out.append(str(p))
    return out


def work_dir():
    from .paths import app_dir
    return app_dir() / "Подача mos-gorsud"


# ---------- формы ----------
def _open(port, url):
    from .cdp import Chrome
    from .gas import profile_dir
    ch = Chrome(profile_dir(), port)
    if not ch.running():
        raise RuntimeError("Окно браузера программы не открыто: вкладка «Мосгорсуд» → «Открыть личный кабинет».")
    return ch


def fill_access(port, data, url=ACCESS_ADD):
    """Ходатайство об ознакомлении с материалами дела. data: court, process, number, status, title, file, pages,
    authority [файлы], agree (bool). Возвращает перечень выполненного; «!» — что сделать вручную."""
    ch = _open(port, url)
    rep = []
    with ch.tab(url.split("/lk/")[0], url) as t:
        t.navigate(url)
        if not t.wait("document.querySelector('.v-select') || !document.querySelector('a[href*=\"/lk/logout\"]')", 30) \
                or not t.eval("!!document.querySelector('a[href*=\"/lk/logout\"]')"):
            raise RuntimeError("Вход в личный кабинет mos-gorsud.ru не выполнен — нажмите «Открыть личный кабинет».")
        time.sleep(1)
        if not _required_choice(t, rep, "суд", "Суд, в котором", data.get("court")):
            return rep
        time.sleep(0.8)
        if not _required_choice(t, rep, "производство", "Производство", data.get("process")):
            return rep
        _step(rep, "номер дела", fill_text(t, "Номер дела", data.get("number")), data.get("number"))
        if not _required_choice(t, rep, "статус участника", "Статус участника", data.get("status")):
            return rep
        files = with_pages([data["file"]] if data.get("file") else [], work_dir())
        if files:
            pages = data.get("pages") or pages_of(files[0])
            fill_text(t, "Название документа", data.get("title") or "Ходатайство об ознакомлении с материалами дела")
            if pages:
                fill_text(t, "Количество страниц", pages)
            else:
                rep.append("!укажите количество страниц ходатайства")
            _step(rep, "файл ходатайства", attach(t, "1. Ходатайство", files), "да")
        else:
            rep.append("!приложите файл ходатайства")
        auth = with_pages(data.get("authority") or [], work_dir())
        if auth:
            _step(rep, f"документы о полномочиях ({len(auth)})", attach(t, "2. Документы", auth), "да")
        if data.get("agree", True):
            set_checkbox(t, "confidential"); set_checkbox(t, "materialOverview")
            rep.append("согласия отмечены")
        t.call("Page.bringToFront")
        _handoff(t)
    rep.append("!проверьте форму и нажмите «Подать ходатайство»")
    return rep


def fill_document_step1(port, data, url=DOCS_ADD):
    """«Подать документ», первый шаг. data: court, process, representative (bool), authority [файлы], diploma (файл),
    applicant_type, last, first, middle. Возвращает перечень выполненного; «!» — что сделать вручную."""
    ch = _open(port, url)
    rep = []
    with ch.tab(url.split("/lk/")[0], url) as t:
        if "/lk/docs/add" not in (t.eval("location.href") or ""):
            t.navigate(url)
        if not t.wait("document.querySelector('.v-select') || !document.querySelector('a[href*=\"/lk/logout\"]')", 30) \
                or not t.eval("!!document.querySelector('a[href*=\"/lk/logout\"]')"):
            raise RuntimeError("Вход в личный кабинет mos-gorsud.ru не выполнен — нажмите «Открыть личный кабинет».")
        time.sleep(1)
        if not _required_choice(t, rep, "суд", "Суд", data.get("court")):
            return rep
        time.sleep(0.8)
        if not _required_choice(t, rep, "производство", "Производство", data.get("process")):
            return rep
        if data.get("representative", True):
            _step(rep, "способ обращения «Я являюсь представителем»",
                  click_text(t, ".radiobox__button", "Я являюсь представителем"), "да")
            time.sleep(0.8)
            auth = with_pages(data.get("authority") or [], work_dir())
            if auth:
                _step(rep, "документ о полномочиях", attach(t, "Документ, подтверждающий полномочия", auth), "да")
            else:
                rep.append("!приложите документ, подтверждающий полномочия (доверенность)")
            if data.get("diploma") and "Московский городской суд" in (data.get("court") or ""):
                _step(rep, "диплом", attach(t, "Документ, подтверждающий", with_pages([data["diploma"]], work_dir()), nth=1)
                      or attach(t, "Документ об образовании", with_pages([data["diploma"]], work_dir())), "да")
        if data.get("last"):
            if not _required_choice(t, rep, "тип заявителя", "Тип субъекта", data.get("applicant_type") or "Физическое лицо",
                                    heading="Заявители"):
                return rep
            time.sleep(0.5)
            for label, key in (("Фамилия", "last"), ("Имя", "first"), ("Отчество", "middle")):
                if data.get(key):
                    _step(rep, label.lower(), fill_text(t, label, data[key], heading="Заявители"), data[key])
        t.call("Page.bringToFront")
        _handoff(t)
    rep.append("!дополните сведения о заявителе (дата и место рождения, документ, телефон, адреса), затем нажмите "
               "«Продолжить» и на шаге «Электронный документ» — «Заполнить: документ и файлы»")
    return rep


APPLICANT_FIELDS = [   # (ключ, варианты подписи поля на портале — по началу текста)
    ("birth_date", ("Дата рождения",)),
    ("birth_place", ("Место рождения",)),
    ("reg_address", ("Адрес регистрации", "Адрес места жительства", "Адрес места нахождения", "Юридический адрес")),
    ("stay_address", ("Фактический адрес", "Адрес фактического", "Адрес места пребывания")),
    ("phone", ("Телефон", "Номер телефона", "Контактный телефон")),
    ("email", ("Электронная почта", "Адрес электронной почты", "E-mail", "Email")),
    ("inn", ("ИНН",)),
    ("snils", ("СНИЛС",)),
    ("ogrn", ("ОГРН",)),
    ("passport", ("Серия и номер", "Номер документа", "Паспорт")),
]


def fill_applicant(port, data, url=DOCS_ADD):
    """Сведения о заявителе на первом шаге «Подать документ» (раздел «Заявители») — из окна «Стороны спора».
    Поля, которых на странице нет или подпись которых отличается, перечисляются для заполнения вручную."""
    ch = _open(port, url)
    rep = []
    with ch.tab(url.split("/lk/")[0], url) as t:
        if "/lk/docs/add" not in (t.eval("location.href") or ""):
            t.navigate(url)
            rep.append("!открыта форма «Подать документ» — выберите суд и производство, затем повторите заполнение заявителя")
        if not t.wait("document.querySelector('.v-select') || !document.querySelector('a[href*=\"/lk/logout\"]')", 30) \
                or not t.eval("!!document.querySelector('a[href*=\"/lk/logout\"]')"):
            raise RuntimeError("Вход в личный кабинет mos-gorsud.ru не выполнен — нажмите «Открыть личный кабинет».")
        time.sleep(0.5)
        if not _required_choice(t, rep, "тип заявителя", "Тип субъекта", data.get("applicant_type") or "Физическое лицо",
                                heading="Заявители"):
            return rep
        time.sleep(0.5)
        names = ((("Наименование", "org_name"),) if data.get("org_name") and not data.get("last") else
                 (("Фамилия", "last"), ("Имя", "first"), ("Отчество", "middle")))
        for label, key in names:
            if data.get(key):
                _step(rep, label.lower(), fill_text(t, label, data[key], heading="Заявители"), data[key])
        for key, labels in APPLICANT_FIELDS:
            v = (data.get(key) or "").strip()
            if not v:
                continue
            ok = any(fill_text(t, lab, v, heading="Заявители") for lab in labels)
            if ok:
                rep.append(f"{labels[0].lower()}: {v}")
            else:
                rep.append(f"!{labels[0].lower()}: поле не найдено — внесите вручную ({v})")
        t.call("Page.bringToFront")
        _handoff(t)
    rep.append("!проверьте сведения о заявителе на странице")
    return rep


def fill_document_step2(port, data, url=DOCS_ADD):
    """«Подать документ», шаг «Электронный документ». data: doc_type, main (файл), attachments [файлы], receipt (файл),
    free (bool)."""
    ch = _open(port, url)
    rep = []
    with ch.tab(url.split("/lk/")[0], url) as t:
        _lib(t)
        if not t.eval("Array.from(document.querySelectorAll('h2')).some(h => __cm.visible(h) && /Электронный документ/.test(h.textContent))"):
            raise RuntimeError("Откройте в окне браузера шаг «Электронный документ» формы «Подать документ».")
        if not _required_choice(t, rep, "тип документа", "Тип документа", data.get("doc_type"),
                                heading="Электронный документ"):
            return rep
        time.sleep(0.8)
        main = with_pages([data["main"]] if data.get("main") else [], work_dir())
        if main:
            _step(rep, "суть заявления (файл)", attach(t, "Суть заявления", main), "да")
        else:
            rep.append("!приложите файл документа")
        att = with_pages(data.get("attachments") or [], work_dir())
        if att:
            _step(rep, f"приложения ({len(att)})", attach(t, "Приложения к заявлению", att), "да")
        if data.get("receipt"):
            _step(rep, "квитанция", attach(t, "Квитанция об оплате", with_pages([data["receipt"]], work_dir())), "да")
        elif data.get("free"):
            set_checkbox(t, "freePayment")
            rep.append("отмечено освобождение от госпошлины")
        elif data.get("doc_type") in FEE_TYPES:
            rep.append("!приложите квитанцию об оплате госпошлины или отметьте освобождение от её уплаты")
        t.call("Page.bringToFront")
        _handoff(t)
    rep.append("!заполните «Другие участники процесса» (если требуется) и нажмите «Подать документ»")
    return rep


def _handoff(t):
    """Форма заполнена и передана человеку: браузер программы не закрывается по простою, пока вкладку не закрыли или
    не прошло 4 часа (cdp.handoff, пакет W5-B)."""
    try:
        from .cdp import handoff
        # url="" - многошаговая форма меняет адрес после «Продолжить»: отметка снимается только по закрытию вкладки
        handoff(t, "подача документа в mos-gorsud.ru", url="")
    except Exception:  # noqa - отметка не ставится: закрытие удержит распознавание заполненной формы
        pass


def _required_choice(t, rep, name, label, value, **kwargs):
    """Stop dependent draft actions when a critical choice is not confirmed."""
    selected = select(t, label, value or "", **kwargs)
    if selected:
        _step(rep, name, True, value)
        return True
    rep.append(f"!{name}: выбор не подтверждён; подготовка остановлена. Проверьте форму вручную.")
    t.call("Page.bringToFront")
    _handoff(t)
    return False


def _step(rep, name, ok, value):
    if not value:
        return
    rep.append(name if ok else f"!{name}: не удалось выбрать «{value}» — укажите вручную")
