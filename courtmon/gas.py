"""ГАС «Правосудие» (ej.sudrf.ru): обращения, поданные в электронном виде, и подготовка новых обращений.

Отдельный сервис программы. Работа ведётся в отдельном окне Chrome (см. cdp.py). Вход — по логину и паролю Госуслуг
из настроек (программа заполняет форму сама; одноразовый код вводите вы либо программа, если указан секретный ключ
приложения-аутентификатора) или по электронной подписи. Программа:
- читает раздел «Обращения» (номер, суд, дело, вид, статус, история рассмотрения) и сообщает об изменениях;
- сохраняет квитанции об отправке и протоколы проверки подписи;
- заполняет форму «Обращения граждан» (Федеральный закон от 02.05.2006 № 59-ФЗ) по вашим данным,
  но НЕ отправляет её: проверку и нажатие «Отправить» выполняете вы.

Разметка проверена на страницах сайта от 26.09.2026 (раздел «Обращения», форма «Обращения граждан»).
"""
import base64
import json
import re
import time
from datetime import datetime
from pathlib import Path

from .paths import app_dir


def BeautifulSoup(*args, **kwargs):
    """bs4 и lxml загружаются при первом разборе страницы, а не при импорте модуля (W6-A, backlog №8; как sudrf)."""
    from bs4 import BeautifulSoup as _BS
    return _BS(*args, **kwargs)


EJ = "https://ej.sudrf.ru"
# С ноября 2026 года раздел «Обращения» (/appeals/) упразднён (ошибка 404): «История обращений» разделена на
# процессуальные обращения и обращения граждан (59-ФЗ); разметка таблиц и запрос /api/appealsHistory/list прежние.
APPEALS_URL = EJ + "/history/appeals/"
LETTERS_HISTORY_URL = EJ + "/history/letters/"
HISTORY_URLS = (APPEALS_URL, LETTERS_HISTORY_URL)
LETTERS_URL = EJ + "/letters/"        # форма подачи обращения гражданина
KIND = "ГАС «Правосудие»"

REGIONS = ['Алтайский край', 'Амурская область', 'Архангельская область', 'Астраханская область', 'Белгородская область',
           'Брянская область', 'Владимирская область', 'Волгоградская область', 'Вологодская область', 'Воронежская область',
           'Город Москва', 'Город Санкт-Петербург', 'Город Севастополь', 'Донецкая Народная Республика',
           'Еврейская автономная область', 'Забайкальский край', 'Ивановская область', 'Иркутская область',
           'Кабардино-Балкарская Республика', 'Калининградская область', 'Калужская область', 'Камчатский край',
           'Карачаево-Черкесская Республика', 'Кемеровская область - Кузбасс', 'Кировская область', 'Костромская область',
           'Краснодарский край', 'Красноярский край', 'Курганская область', 'Курская область', 'Ленинградская область',
           'Липецкая область', 'Луганская Народная Республика', 'Магаданская область', 'Московская область',
           'Мурманская область', 'Ненецкий автономный округ', 'Нижегородская область', 'Новгородская область',
           'Новосибирская область', 'Омская область', 'Оренбургская область', 'Орловская область', 'Пензенская область',
           'Пермский край', 'Приморский край', 'Псковская область', 'Республика Адыгея', 'Республика Алтай',
           'Республика Башкортостан', 'Республика Бурятия', 'Республика Дагестан', 'Республика Ингушетия',
           'Республика Калмыкия', 'Республика Карелия', 'Республика Коми', 'Республика Крым', 'Республика Марий Эл',
           'Республика Мордовия', 'Республика Саха (Якутия)', 'Республика Северная Осетия-Алания', 'Республика Татарстан',
           'Республика Тыва', 'Республика Хакасия', 'Ростовская область', 'Рязанская область', 'Самарская область',
           'Саратовская область', 'Сахалинская область', 'Свердловская область', 'Смоленская область',
           'Ставропольский край', 'Тамбовская область', 'Тверская область', 'Территории за пределами РФ', 'Томская область',
           'Тульская область', 'Тюменская область', 'Удмуртская Республика', 'Ульяновская область', 'Хабаровский край',
           'Ханты-Мансийский автономный округ - Югра (Тюменская область)', 'Херсонская область', 'Челябинская область',
           'Чеченская Республика', 'Чувашская Республика - Чувашия', 'Чукотский автономный округ',
           'Ямало-Ненецкий автономный округ', 'Ярославская область']

# субъект РФ в справочнике судов программы -> регион на сайте
REGION_ALIASES = {"г. Москва": "Город Москва", "г. Санкт-Петербург": "Город Санкт-Петербург",
                  "г. Севастополь": "Город Севастополь", "Кассация": "Город Москва"}


def profile_dir():
    return app_dir() / "ГАС-браузер"


def files_dir():
    p = app_dir() / "ГАС Правосудие"
    p.mkdir(parents=True, exist_ok=True)
    return p


def region_for(court_region):
    r = REGION_ALIASES.get(court_region or "", court_region or "")
    return r if r in REGIONS else ""


# ---------- разбор раздела «Обращения» ----------
def _txt(el):
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el is not None else ""


def parse_appeals(html):
    """Строки таблицы обращений: [{number, date, court, region, case_number, kind, status, process_id, history}]."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table.table-history")
    if table is None:
        return []
    out = []
    cur = None
    bodies = table.find_all("tbody", recursive=False) or [table]
    for tr in [tr for b in bodies for tr in b.find_all("tr", recursive=False)]:
        if "tr-expanded" in (tr.get("class") or []):
            if cur is not None:
                cur["history"] = _parse_history(tr)
            continue
        tds = tr.find_all("td", recursive=False)
        if len(tds) < 5:
            continue
        head = _txt(tds[1])
        m = re.search(r"№\s*(\S+)", head)
        d = re.search(r"от\s*(\d{2}\.\d{2}\.\d{4}(?:\s+\d{1,2}:\d{2})?)", head)
        court_a = tds[2].find("a")
        court = _txt(court_a) if court_a else ""
        rest = _txt(tds[2])
        region = ""
        rm = re.search(r"\(([^()]+)\)", rest[len(court):] if court and rest.startswith(court) else rest)
        if rm:
            region = rm.group(1).strip()
        cm = re.search(r"Дело\s*№\s*(.+?)$", rest)
        kind = _txt(tds[3])
        extra = re.search(r"Обращения граждан\s*\(\s*(.+?)\s*\)\s*$", kind) or re.search(r"Обращения граждан\s*\(\s*(.+?)\s*\)", rest)
        if extra:
            kind = f"Обращение гражданина: {extra.group(1)}"
        status_el = tds[4].select_one(".appeal-status-text")
        copy = tds[4].find("a", href=re.compile(r"process_id="))
        pid = re.search(r"process_id=([\w-]+)", copy["href"]).group(1) if copy else ""
        cur = {"number": m.group(1) if m else "", "date": d.group(1) if d else "", "court": court, "region": region,
               "case_number": cm.group(1).strip() if cm else "", "kind": kind,
               "status": _txt(status_el) if status_el else _txt(tds[4]).split("История")[0].strip(),
               "process_id": pid, "history": None}
        if cur["number"]:
            out.append(cur)
    return out


def _parse_history(tr):
    items = []
    for row in tr.select("table.status-history tr"):
        tds = row.find_all("td", recursive=False)
        if len(tds) < 2:
            continue
        b = tds[1].find("b")
        i = tds[1].find("i")
        files = []
        if len(tds) > 2:
            for a in tds[2].find_all("a", href=True):
                name = _txt(a)
                signed = "Подписано" in _txt(a.parent)
                files.append({"name": name, "url": a["href"], "signed": signed})
        items.append({"time": _txt(tds[0]), "status": _txt(b) if b else _txt(tds[1]),
                      "comment": _txt(i) if i else "", "files": files})
    return items


# ---------- работа в окне браузера ----------
def port_of(db=None):
    """Порт управления окном браузера ГАС. Читается из базы в том потоке, где база открыта."""
    from .cdp import DEFAULT_PORT
    try:
        return int((db.get_setting("gas_port", "") if db is not None else "") or DEFAULT_PORT)
    except (ValueError, TypeError):
        return DEFAULT_PORT


def chrome(db_or_port=None):
    """Окно браузера ГАС. Принимает номер порта (для фоновых задач) либо базу (только в её собственном потоке)."""
    from .cdp import Chrome
    port = db_or_port if isinstance(db_or_port, int) else port_of(db_or_port)
    return Chrome(profile_dir(), port)


def _hold(ch, reason):
    """Признак «вход / подача документов» на время операции: закрытие браузера по простою запрещено."""
    import contextlib
    from .cdp import hold
    key = getattr(ch, "key", None)
    return hold(key, reason) if key else contextlib.nullcontext()


def _manual_pending(ch):
    """Не начинаем новый вход поверх формы/кода, уже переданных пользователю."""
    from urllib.parse import urlparse
    from .cdp import handoffs
    key = getattr(ch, "key", None)
    if not key:
        return False
    try:
        pages = ch.pages()
        # Даже без явной отметки уже открытая страница Госуслуг может быть входом другого портала.
        return bool(handoffs(key, pages)) or any(
            urlparse(p.get("url") or "").hostname == "esia.gosuslugi.ru" for p in pages)
    except Exception:  # noqa - состояние не подтверждено: не трогаем чужой сеанс
        return True


def keep_browser_reason(db):
    """Причина держать браузер программы открытым по настройкам (для cdp.close_idle(busy=...)) или пустая строка:
    при чтении ГАС «Правосудие» и личного кабинета «по интервалу» фоновая служба читает порталы, только если окно
    открыто, - закрытие по простою отключило бы это чтение."""
    try:
        from . import blocks
        if not blocks.block_enabled(db, "portals"):
            return ""
    except Exception:  # noqa - блоков нет (старые версии): порталы включены
        pass
    if (db.get_setting("portals_mode", "daily") or "daily") == "daily":
        return ""
    if db.get_setting("gas_enabled", "1") == "1" or db.get_setting("mos_lk_enabled", "1") == "1":
        return "чтение ГАС «Правосудие» и личного кабинета по интервалу"
    return ""


def open_site(db=None, cfg=None, status=None):
    """Открыть окно ГАС «Правосудие». При входе по логину и паролю Госуслуг (cfg — см. login_config)
    программа сама заполняет форму входа; одноразовый код вводит пользователь (или программа — если в настройках
    указан секретный ключ приложения-аутентификатора). Возвращает текст о результате."""
    ch = chrome(db)
    if ch.running():
        with ch.tab(LOGIN_TABS, APPEALS_URL) as t:
            t.call("Page.bringToFront")
    else:
        ch.launch(APPEALS_URL)
    if not cfg or cfg.get("method") != "password":
        return "Окно открыто. Войдите по электронной подписи: «Войти с помощью электронной подписи», сертификат, PIN-код."
    ok, msg = auto_login(ch.port, cfg, status)
    return msg


# ---------- вход по логину и паролю Госуслуг ----------
ESIA = "https://esia.gosuslugi.ru"
LOGIN_TABS = (EJ, ESIA)
# Запрос одноразового кода у пользователя в окне программы: otp_hook.ASKER(текст, попытка) -> строка цифр или None
# (пользователь выбрал ввод в браузере); ставит ui_otp.install в процессе окна. В серверах MCP и фоновых
# проверках (stop_at_otp) не используется. CODE_ASKER - для подмены в тестах.
CODE_ASKER = None
OTP_CHECK_S = 5          # сколько ждать проверки введённого кода Госуслугами, прежде чем спросить новый

LOGIN_METHODS = {"password": "Логин и пароль Госуслуг (+ одноразовый код)", "sign": "Электронная подпись (УКЭП)"}


def login_config(db):
    """Параметры входа из настроек. Читать в потоке базы, в фоновые задачи передавать готовый словарь."""
    return {"method": db.get_setting("gas_login_method", "password") or "password",
            "login": (db.get_setting("esia_login", "") or "").strip(),
            "password": db.get_setting("esia_password", "") or "",
            "totp": (db.get_setting("esia_totp", "") or "").strip(),
            "auto": db.get_setting("gas_autologin", "1") == "1",
            "mos_role": db.get_setting("mos_role", "") or ""}


def totp(secret, now=None, step=30, digits=6):
    """Одноразовый код (RFC 6238, как в Google Authenticator) по секретному ключу в кодировке Base32."""
    import hashlib
    import hmac
    import struct
    import time
    key = re.sub(r"[\s-]", "", secret or "").upper()
    if not key:
        raise ValueError("не указан секретный ключ")
    try:
        raw = base64.b32decode(key + "=" * (-len(key) % 8))
    except Exception:  # noqa
        raise ValueError("секретный ключ указан неверно (ожидается строка из латинских букв A–Z и цифр 2–7)")
    counter = int((time.time() if now is None else now) // step)
    h = hmac.new(raw, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = h[-1] & 15
    return str((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


def _digits(s):
    d = re.sub(r"\D", "", s or "")
    return ("7" + d[1:]) if len(d) == 11 and d[0] in "78" else d


# Признак выполненного входа — ссылка «Выход» (li#logout-link) в меню сайта. Её текст виден только на узком экране
# (класс hidden-sm hidden-md hidden-lg), а в узком окне сворачивается всё меню, поэтому проверяется наличие элемента,
# а не видимый текст страницы.
LOGOUT_JS = ("(document.getElementById('logout-link') || Array.from(document.querySelectorAll('a')).some(a => "
             "/authMngr\\[op\\]=logout|authMngr%5Bop%5D=logout/.test(a.getAttribute('href') || '') || a.title === 'Выход'))")

STAGE_JS = r"""(() => {
  const t = document.body ? document.body.innerText : '';
  const esia = location.origin === 'https://esia.gosuslugi.ru';
  const errs = () => Array.from(document.querySelectorAll('[class*="error"], [class*="Error"], .text-red, [role="alert"]'))
      .filter(e => e.offsetParent !== null).map(e => e.innerText.trim()).filter(Boolean).join(' ').slice(0, 300);
  if (!esia && LOGOUT && !/Авторизация пользователя/.test(t) && !document.querySelector('button.esiaLogin')) return {origin: location.origin, stage: 'logged'};
  if (document.querySelector('button.esiaLogin')) {
    const c = document.querySelector('#iAgree');
    return {origin: location.origin, stage: 'ej-login', agreed: !c || c.checked};
  }
  const otp = document.querySelectorAll('input[autocomplete="one-time-code"]');
  if (otp.length) return {origin: location.origin, stage: 'otp', n: otp.length, err: errs()};
  const pw = document.querySelector('#password');
  if (pw) {
    const lg = document.querySelector('#login');
    const other = Array.from(document.querySelectorAll('button')).some(b => /Другой пользователь/.test(b.textContent));
    return {origin: location.origin, stage: 'password', hasLogin: !!lg, loginVal: lg ? lg.value : '', other: other, err: errs(),
            remembered: other ? ((t.match(/\+?\d[\d\s()-]{9,}\d/) || [''])[0]) : ''};
  }
  if (esia) return {origin: location.origin, stage: 'esia-other', text: t.slice(0, 300)};
  if (location.host === 'ej.sudrf.ru') return {origin: location.origin, stage: 'ej-other'};
  return {origin: location.origin, stage: 'other', url: location.href};
})()""".replace("LOGOUT", LOGOUT_JS)

CLICK_JS = r"""((sel, text) => {
  const el = Array.from(document.querySelectorAll(sel)).find(b => b.offsetParent !== null &&
      (!text || b.textContent.trim() === text));
  if (!el) return false;
  el.click(); return true;
})"""


def _type(t, selector, text):
    """Ввод текста в поле так, как это делает человек (поддерживается любыми формами сайта)."""
    ok = t.eval("(() => { const e = document.querySelector(%s); if (!e) return false; e.focus();"
                " if (e.select) e.select(); return true; })()" % json.dumps(selector))
    if ok:
        t.call("Input.insertText", text=text)
        t.eval("(() => { const e = document.activeElement; if (e) e.dispatchEvent(new Event('change', {bubbles: true})); })()")
    return bool(ok)


# The remote object is resolved before any secret is passed to CDP. Binding the
# next call to that input, rather than global Input.insertText, means a replaced
# document cannot receive the secret via a newly focused field.
_CREDENTIAL_SET_JS = """function(value, origin) {
    if (location.origin !== origin || window.top !== window ||
        !(this instanceof HTMLInputElement) || this.ownerDocument !== document ||
        !this.isConnected || this.disabled || this.readOnly || !this.getClientRects().length) return false;
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    if (typeof setter !== 'function') return false;
    this.focus();
    if (location.origin !== origin || this.ownerDocument !== document || !this.isConnected) return false;
    setter.call(this, value);
    if (this.value !== value) return false;
    this.dispatchEvent(new Event('input', {bubbles: true}));
    if (this.isConnected) this.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
}"""


def _credential_input(t, selector, text, *, index=0, count=1):
    """Use only the exact ESIA top-level document and a bound input object."""
    if type(index) is not int or type(count) is not int or not (0 <= index < count <= 16):
        return False
    oid = None
    try:
        # First resolve the input without any secret in the expression.
        expr = ("(() => { if (location.origin !== %s || window.top !== window) return null;"
                " const all = document.querySelectorAll(%s); if (all.length !== %d) return null;"
                " const e = all[%d]; return e instanceof HTMLInputElement && !e.disabled && !e.readOnly"
                " && e.isConnected && e.getClientRects().length ? e : null; })()" %
                (json.dumps(ESIA), json.dumps(selector), count, index))
        result = t.call("Runtime.evaluate", expression=expr, returnByValue=False, timeout=10)
        if result.get("exceptionDetails"):
            return False
        oid = (result.get("result") or {}).get("objectId")
        if not isinstance(oid, str) or not oid:
            return False
        # A redirect between resolution and this call destroys its remote
        # object; CDP refuses the stale call instead of typing in the new page.
        result = t.call("Runtime.callFunctionOn", objectId=oid, functionDeclaration=_CREDENTIAL_SET_JS,
                        arguments=[{"value": text}, {"value": ESIA}], returnByValue=True, userGesture=True, timeout=10)
        return not result.get("exceptionDetails") and (result.get("result") or {}).get("value") is True
    except Exception:
        return False  # never expose page errors or credential values
    finally:
        if isinstance(oid, str) and oid:
            try:
                t.call("Runtime.releaseObject", objectId=oid, timeout=5)
            except Exception:
                pass


def _enter_code(t, code, n):
    """Use the verified document for every digit; stop after a context change."""
    if type(n) is not int or not 1 <= n <= 16:
        return False
    selector = 'input[autocomplete="one-time-code"]'
    if n == 1:
        return _credential_input(t, selector, code)
    if len(code) != n:
        return False
    return all(_credential_input(t, selector, digit, index=i, count=n) for i, digit in enumerate(code))


def _origin_click(t, selector, text, origin):
    """Execute the click in the same expression as its origin check."""
    try:
        expr = ("(() => { if (location.origin !== %s || window.top !== window) return false;"
                " const all = Array.from(document.querySelectorAll(%s)).filter(e => e.getClientRects().length"
                " && !e.disabled && (!%s || e.textContent.trim() === %s));"
                " if (all.length !== 1) return false; all[0].click(); return true; })()" %
                (json.dumps(origin), json.dumps(selector), json.dumps(text), json.dumps(text)))
        return t.eval(expr, timeout=10) is True
    except Exception:
        return False


_AUTH_MANUAL = "Автоматический вход остановлен: адрес или поле не подтверждены. Откройте официальный вход и завершите его вручную."


def _click(t, selector, text=""):
    return bool(t.eval(CLICK_JS + "(%s, %s)" % (json.dumps(selector), json.dumps(text))))


def login_loop(t, cfg, status=None, timeout=300, stop_at_otp=False, start_url=APPEALS_URL, logged_js=None,
               on_other=None, done_text="Вход в ГАС «Правосудие» выполнен."):
    """Пошаговый вход: согласие и «Войти» на ej.sudrf.ru → логин и пароль на Госуслугах → одноразовый код.
    Возвращает (успех, сообщение). stop_at_otp — не ждать ввода кода пользователем (для фоновой проверки)."""
    import time
    say = status or (lambda _m: None)
    if not cfg.get("password"):
        return False, "В настройках не указан пароль от Госуслуг (Настройки → ГАС «Правосудие»)."
    t0 = time.time()
    sent_pw = 0.0
    pw_tries = 0
    ej_clicks = 0
    navs = 0
    last_code = ""
    asked_code = False
    ask_tries = 0
    entered_at = 0.0
    other_since = None
    read_failures = 0
    while time.time() - t0 < timeout:
        try:
            if logged_js and t.eval(f"(() => {{ try {{ return !!({logged_js}); }} catch (e) {{ return false; }} }})()",
                                    timeout=10):
                say(done_text)
                return True, done_text
            st = t.eval(STAGE_JS, timeout=10) or {}
            if not isinstance(st, dict) or not st.get("stage"):
                raise RuntimeError("Этап входа не определён")
        except Exception:  # noqa - перезагрузка страницы, но не бесконечные обращения к потерянной вкладке
            read_failures += 1
            if read_failures >= 3:
                return False, "Связь со страницей входа потеряна после трёх попыток. Повторите вход позже."
            time.sleep(1)
            continue
        read_failures = 0
        stage = st.get("stage")
        origin = st.get("origin")
        if stage in ("password", "otp") and origin != ESIA:
            return False, _AUTH_MANUAL
        if stage == "ej-login" and origin != EJ:
            return False, _AUTH_MANUAL
        if stage == "logged" and not logged_js and origin != EJ:
            return False, _AUTH_MANUAL
        if logged_js and stage == "logged":
            stage = "other"          # признак входа другого сайта (ГАС) здесь не применяется
        if stage not in ("ej-other", "other"):
            other_since = None
        if stage == "logged":
            say(done_text)
            return True, done_text
        if stage == "ej-login":
            if ej_clicks >= 3:
                return False, "Страница входа ГАС «Правосудие» не переходит на Госуслуги — войдите вручную."
            if not st.get("agreed"):
                if not _origin_click(t, "#iAgree", "", EJ):
                    return False, _AUTH_MANUAL
            if not _origin_click(t, "button.esiaLogin", "", EJ):
                return False, _AUTH_MANUAL
            ej_clicks += 1
            say("Переход на страницу входа Госуслуг…")
            time.sleep(3)
            continue
        if stage == "password":
            if st.get("err") and sent_pw:
                return False, "Госуслуги не приняли логин или пароль: " + st["err"]
            if sent_pw and time.time() - sent_pw < 15:
                time.sleep(1)
                continue
            if pw_tries >= 2:
                return False, "Госуслуги не пропускают дальше страницы пароля — войдите вручную."
            want = _digits(cfg.get("login"))
            have = _digits(st.get("remembered"))
            if st.get("other") and want and have and len(want) == 11 and want != have:
                if not _origin_click(t, "button", "Другой пользователь", ESIA):
                    return False, _AUTH_MANUAL
                time.sleep(2)
                continue
            if st.get("hasLogin"):
                if not cfg.get("login"):
                    return False, "В настройках не указан логин Госуслуг (телефон, эл. почта или СНИЛС)."
                if (st.get("loginVal") or "").strip() != cfg["login"]:
                    if not _credential_input(t, "#login", cfg["login"]):
                        return False, _AUTH_MANUAL
            if not _credential_input(t, "#password", cfg["password"]):
                return False, _AUTH_MANUAL
            time.sleep(0.3)
            if not _origin_click(t, "button.plain-button:not(.plain-button_white)", "Войти", ESIA):
                if not _origin_click(t, "button", "Войти", ESIA):
                    return False, _AUTH_MANUAL
            sent_pw = time.time()
            pw_tries += 1
            say("Логин и пароль Госуслуг введены…")
            continue
        if stage == "otp":
            secret = cfg.get("totp")
            if secret:
                try:
                    code = totp(secret)
                except ValueError as ex:
                    return False, f"Секретный ключ аутентификатора: {ex}."
                if code != last_code:
                    if last_code:
                        say("Код не принят — пробую следующий…")
                    if not _enter_code(t, code, st.get("n") or 1):
                        return False, _AUTH_MANUAL
                    last_code = code
                    say("Одноразовый код введён…")
                time.sleep(2)
                continue
            from . import otp_hook
            asker = None if stop_at_otp else (cfg.get("ask_code") or CODE_ASKER or otp_hook.ASKER)
            if asker is not None and ask_tries < 5:
                if entered_at and time.time() - entered_at < OTP_CHECK_S:
                    time.sleep(1)                    # код введён - ждём, пока Госуслуги его проверят
                    continue
                text = ("Введите одноразовый код из приложения-аутентификатора." if not ask_tries else
                        "Госуслуги не приняли код (возможно, он истёк). Введите новый код.")
                if st.get("err") and ask_tries:
                    text += "\nСообщение Госуслуг: " + str(st["err"])[:200]
                try:
                    code = asker(text, ask_tries)
                except Exception:  # noqa - окно программы недоступно: вводит пользователь в браузере
                    code = None
                code = re.sub(r"\D", "", code or "")
                if code:
                    ask_tries += 1
                    if not _enter_code(t, code, st.get("n") or 1):
                        return False, _AUTH_MANUAL
                    entered_at = time.time()
                    say("Одноразовый код введён…")
                    continue
                ask_tries = 5                        # пользователь выбрал ввод в браузере
            if not asked_code:
                asked_code = True
                try:
                    t.call("Page.bringToFront")
                except Exception:  # noqa
                    pass
                from .cdp import handoff
                handoff(t, "вход через Госуслуги ждёт одноразового кода")
                say("Введите в окне браузера одноразовый код из приложения-аутентификатора.")
                if stop_at_otp:
                    return False, "Госуслуги ждут одноразовый код: введите его в окне ГАС «Правосудие»."
            time.sleep(1)
            continue
        if stage in ("ej-other", "other") and on_other is not None and on_other(t, st):
            other_since = None
            time.sleep(2)
            continue
        if stage in ("ej-other", "other"):
            other_since = other_since or time.time()
            if time.time() - other_since < 6:       # возможно, промежуточная страница (возврат с Госуслуг)
                time.sleep(1)
                continue
            other_since = None
            if navs >= 2:
                return False, "Не удалось открыть страницу входа ГАС «Правосудие»."
            navs += 1
            t.navigate(start_url)
            time.sleep(1)
            continue
        time.sleep(1)          # промежуточные страницы Госуслуг
    return False, "Вход не завершён за отведённое время — завершите его в окне браузера."


def auto_login(port, cfg, status=None, timeout=300, stop_at_otp=False):
    """Вход в ГАС «Правосудие» по логину и паролю Госуслуг в окне программы (порт — номер порта окна)."""
    from .cdp import CdpError
    ch = chrome(port)
    try:
        with _hold(ch, "вход в ГАС «Правосудие»"):
            if not ch.running():
                ch.launch(APPEALS_URL)
            # История и страница авторизации, но не произвольная вкладка ГАС с черновиком.
            with ch.tab((APPEALS_URL, ESIA), APPEALS_URL) as t:
                return login_loop(t, cfg, status, timeout, stop_at_otp)
    except CdpError as ex:
        return False, f"Нет связи с окном браузера: {ex}"


LOGGED_JS = r"""(() => {
  const logout = %s;
  const t = document.body ? document.body.innerText : '';
  const p = document.querySelector('#profile-link a');
  return {url: location.href,
          loggedIn: location.host === 'ej.sudrf.ru' && !!logout && !/Авторизация пользователя/.test(t)
                    && !document.querySelector('button.esiaLogin'),
          user: p ? p.textContent.replace(/\s+/g, ' ').trim() : ''};
})()""" % LOGOUT_JS


def state(db=None):
    """Состояние уже открытых страниц, без запуска браузера и новых вкладок."""
    from urllib.parse import urlparse
    from .cdp import Tab
    result = {"browser": False, "loggedIn": False, "user": "", "url": ""}
    ch = chrome(db)
    if not ch.running():
        return result
    result["browser"] = True
    try:
        is_ego = getattr(ch, "kind", "") == "ego"
        pages = ch.rpc("pages", timeout=10, _activity=False) if is_ego else ch.pages()
        # Неограниченный обход открытых страниц не нужен для индикатора состояния.
        own_pages = [p for p in (pages or []) if urlparse(p.get("url") or "").hostname == "ej.sudrf.ru"]
        own_pages.sort(key=lambda p: not (p.get("url") or "").startswith(HISTORY_URLS))
        for page in own_pages[:3]:
            try:
                if is_ego:
                    r = ch.rpc("cdp", timeout=15, _activity=False, label=page["label"],
                               method="Runtime.evaluate",
                               params={"expression": LOGGED_JS, "returnByValue": True}, timeout_ms=10000)
                    st = ((r or {}).get("result") or {}).get("value")
                else:
                    with Tab(page["webSocketDebuggerUrl"], timeout=10, activity=False) as t:
                        st = t.eval(LOGGED_JS, timeout=10)
                if isinstance(st, dict) and st.get("loggedIn"):
                    return {**result, **st, "browser": True}
            except Exception:  # noqa - вкладку могли закрыть во время чтения
                continue
    except Exception as ex:  # noqa
        result["error"] = str(ex)
    return result


EXPAND_JS = """(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const rows = () => Array.from(document.querySelectorAll('table.table-history > tbody > tr:not(.tr-expanded)'));
  for (const tr of rows()) {
    const next = tr.nextElementSibling;
    if (next && next.classList.contains('tr-expanded')) continue;
    const a = Array.from(tr.querySelectorAll('a')).find(x => /История рассмотрения/.test(x.textContent));
    if (a) { a.addEventListener('click', e => e.preventDefault(), {once: true}); a.click(); await sleep(250); }
  }
  for (let i = 0; i < 40; i++) {
    const r = rows();
    const done = r.filter(tr => tr.nextElementSibling && tr.nextElementSibling.classList.contains('tr-expanded')
                     && tr.nextElementSibling.querySelector('table.status-history tr')).length;
    if (done >= r.length) break;
    await sleep(500);
  }
  const t = document.querySelector('table.table-history');
  return t ? t.outerHTML : '';
})()"""

NEXT_JS = """(() => {
  const li = Array.from(document.querySelectorAll('ul.pager li')).find(x => /Следующая/.test(x.textContent));
  if (!li || li.classList.contains('disabled')) return false;
  const a = li.querySelector('a'); if (!a) return false;
  a.addEventListener('click', e => e.preventDefault(), {once: true}); a.click();
  return true;
})()"""


API_PART = "/api/appealsHistory"
PERIOD_MONTHS = 6          # поиск на сайте — за период не более шести месяцев
PAGE_LOADED_JS = ("document.querySelector('table.table-history tbody tr') || "
                  "Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === 'Найти') || "
                  "document.querySelector('button.esiaLogin') || /Авторизация пользователя/.test(document.body.innerText)")
DATE_JS = """((idx) => {
  const h = document.getElementById(idx ? 'date_end' : 'date_start');
  if (!h) return null;
  const v = h.value;
  if (!v) return '';
  const d = new Date(v);
  if (isNaN(d)) return v;
  const p = n => String(n).padStart(2, '0');
  return p(d.getDate()) + '.' + p(d.getMonth() + 1) + '.' + d.getFullYear();
})"""
SET_DATE_JS = """((idx, text) => {
  const h = document.getElementById(idx ? 'date_end' : 'date_start');
  const e = h && h.parentElement.querySelector('input[type=text]');
  if (!e) return false;
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, text);
  e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true}));
  e.dispatchEvent(new Event('blur', {bubbles: true}));
  document.documentElement.setAttribute('data-cm-own-fields', '1');   // поле периода меняет программа (cdp.close_idle)
  return true;
})"""


def add_months(d, n):
    """Дата через n месяцев (n < 0 — назад); день, которого нет в месяце, заменяется последним днём месяца."""
    import calendar
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


def periods(years=3, today=None):
    """Шестимесячные периоды поиска от сегодняшнего дня назад: [(с, по)], новые — первыми."""
    from datetime import date, timedelta
    end = today or date.today()
    stop = add_months(end, -12 * max(1, int(years)))
    out = []
    while end > stop:
        start = add_months(end, -PERIOD_MONTHS) + timedelta(days=1)
        out.append((max(start, stop), end))
        end = start - timedelta(days=1)
    return out


def snapshot(t, what):
    """Копия страницы в окне браузера — в папку «Отчёты об ошибках» (для разбора, если сайт повёл себя неожиданно)."""
    try:
        from . import actionlog
        html = t.eval("document.documentElement.outerHTML", timeout=20) or ""
        url = t.eval("location.href", timeout=10) or ""
        folder = actionlog.reports_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"ГАС {what} {datetime.now():%Y-%m-%d %H-%M-%S}.html"
        path.write_text(f"<!-- {url} -->\n" + html, encoding="utf-8")
        actionlog.record(f"ГАС «Правосудие»: {what}; копия страницы — {path.name}")
        return path
    except Exception:  # noqa
        return None


def _open_appeals(t, cfg=None, status=None, url=APPEALS_URL):
    """Страница истории обращений с проверкой входа (при входе по паролю — повторный вход). Возвращает причину неудачи или None."""
    t.navigate(url)
    t.wait(PAGE_LOADED_JS, 40)
    st = t.eval(LOGGED_JS) or {}
    if not st.get("loggedIn") and cfg and cfg.get("method") == "password" and cfg.get("password"):
        ok, msg = login_loop(t, cfg, status, timeout=300 if cfg.get("interactive") else 120,
                             stop_at_otp=not cfg.get("interactive") and not cfg.get("totp"))
        if not ok:
            return f"требуется вход в ГАС «Правосудие»: {msg}"
        t.navigate(url)
        t.wait(PAGE_LOADED_JS, 40)
        st = t.eval(LOGGED_JS) or {}
    if not st.get("loggedIn"):
        return "требуется вход в ГАС «Правосудие»"
    if not t.wait("Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === 'Найти')", 20):
        return "раздел «Обращения» не загрузился (возможно, технические работы на сайте)"
    return None


def _set_period(t, start, end):
    """Период поиска «Дата регистрации с … по …» (даты — datetime.date). Возвращает True, если установлен."""
    for idx, d in ((0, start), (1, end)):
        text = d.strftime("%d.%m.%Y")
        cur = t.eval(DATE_JS + f"({idx})")
        if cur == text or (idx == 1 and cur == "" and d >= datetime.now().date()):
            continue                     # «по» не указано — поиск по сегодняшний день
        sel = "#date_end" if idx else "#date_start"
        _type(t, f"{sel} ~ input[type=text]", text)        # как человек: выделить поле и напечатать дату
        t.eval("(() => { const e = document.activeElement; if (e && e.blur) e.blur(); document.body.click(); })()")
        time.sleep(0.4)
        if t.eval(DATE_JS + f"({idx})") != text:
            t.eval(SET_DATE_JS + f"({idx}, {json.dumps(text)})")
            time.sleep(0.4)
        if t.eval(DATE_JS + f"({idx})") != text:
            return False
    return True


def _api_call(t, action_js, timeout=40):
    """Действие на странице (нажатие «Найти», переход на следующую страницу) с ожиданием ответа сайта.
    Возвращает число обращений в ответе (или None, если его не удалось определить)."""
    t.events.clear()
    if not t.eval(action_js):
        return 0
    req = t.wait_for(lambda ev: ev.get("method") == "Network.requestWillBeSent"
                     and API_PART in ev.get("params", {}).get("request", {}).get("url", ""), 15)
    if req is None:          # запрос не распознан — даём странице время
        time.sleep(4)
        return None
    rid = req["params"]["requestId"]
    fin = t.wait_for(lambda ev: ev.get("method") in ("Network.loadingFinished", "Network.loadingFailed")
                     and ev.get("params", {}).get("requestId") == rid, timeout)
    count = None
    if fin and fin["method"] == "Network.loadingFinished":
        try:
            body = t.call("Network.getResponseBody", requestId=rid).get("body", "")
            data = json.loads(body)
            items = data.get("items") if isinstance(data, dict) else None
            if items is None and isinstance(data, dict):
                items = next((v for v in data.values() if isinstance(v, list)), None)
            count = len(items) if isinstance(items, list) else None
        except Exception:  # noqa
            count = None
    if count == 0:
        return 0
    t.wait("document.querySelector('table.table-history tbody tr')", 10)
    time.sleep(0.5)
    return count


FIND_JS = """(() => {
  const b = Array.from(document.querySelectorAll('button')).find(x => x.textContent.trim() === 'Найти');
  if (!b) return false; b.click(); return true;
})()"""


def _collect(t, max_pages, out, seen):
    """Все страницы результатов текущего поиска (с историей рассмотрения)."""
    for page in range(max(1, max_pages)):
        html = t.eval(EXPAND_JS, timeout=90) or ""
        for a in parse_appeals(html):
            if a["number"] not in seen:
                seen.add(a["number"]); out.append(a)
        if page + 1 >= max_pages:
            break
        if _api_call(t, NEXT_JS) == 0:
            break


def fetch_appeals(db=None, pages=10, period_list=None, cfg=None, status=None):
    """Чтение истории в своих временных вкладках, не касаясь черновиков.
    Возвращает (список, None) или (сохранённые результаты, причина)."""
    ch = chrome(db)
    if not ch.running():
        return [], "окно ГАС «Правосудие» не открыто"
    say = status or (lambda _m: None)
    out, seen, problems = [], set(), []
    login_attempted = False
    for url in HISTORY_URLS:
        part = "обращения граждан" if url == LETTERS_HISTORY_URL else "процессуальные обращения"
        while True:
            # При необходимости входа временная вкладка сначала закрывается.
            # Иначе ch.tab(...) может захватить эту же вкладку, и её finally закроет введённый пользователем OTP.
            with ch.background_tab() as t:
                t.call("Network.enable")
                problem = _open_appeals(t, None, status, url)
                if not problem:
                    for i, per in enumerate(period_list or [None]):
                        if per is not None:
                            say(f"{part.capitalize()} за период {per[0]:%d.%m.%Y} — {per[1]:%d.%m.%Y} ({i + 1} из {len(period_list)})…")
                            if not _set_period(t, *per):
                                snapshot(t, "период поиска не установлен")
                                problems.append(f"{part}: не удалось установить период поиска {per[0]:%d.%m.%Y} — "
                                                f"{per[1]:%d.%m.%Y}; архив не загружен")
                                if i == 0:  # хотя бы последние шесть месяцев (период сайта по умолчанию)
                                    t.navigate(url)
                                    t.wait(PAGE_LOADED_JS, 40)
                                    if _api_call(t, FIND_JS) != 0:
                                        _collect(t, pages, out, seen)
                                break
                        if _api_call(t, FIND_JS) != 0:
                            _collect(t, pages, out, seen)
                elif not problem.startswith("требуется вход"):
                    snapshot(t, f"{part} — " + problem.split(":")[0])
                    problems.append(f"{part}: {problem}")
            if not problem or not problem.startswith("требуется вход"):
                break
            if (cfg and cfg.get("method") == "password" and cfg.get("password") and not login_attempted
                    and not _manual_pending(ch)):
                login_attempted = True
                ok, msg = auto_login(ch.port, cfg, status, timeout=300 if cfg.get("interactive") else 120,
                                     stop_at_otp=not cfg.get("interactive") and not cfg.get("totp"))
                if ok:
                    continue
                return out, f"требуется вход в ГАС «Правосудие»: {msg}"
            return out, problem
    return out, ("; ".join(problems) or None)


def receipt_url(url):
    """Только подтверждённый разметкой истории ГАС endpoint получения приложенного файла.
    Не открываем произвольные адреса в авторизованной вкладке и не следуем перенаправлениям.
    """
    from urllib.parse import parse_qs, urljoin, urlsplit
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        # Не допускаем браузерной неоднозначности с обратной косой чертой и управляющими символами.
        if "\\" in url or any(ord(c) < 32 or ord(c) == 127 for c in url):
            return None
        full = urljoin(EJ + "/", url)
        p = urlsplit(full)
        values = parse_qs(p.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    if (p.scheme != "https" or p.netloc.lower() != "ej.sudrf.ru" or p.fragment
            or p.path != "/api/appealsHistory/getFile" or set(values) != {"fileId"}
            or len(values["fileId"]) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", values["fileId"][0])):
        return None
    return full


def download(db, url, target: Path):
    """Файл истории из того же официального origin; неизвестный формат ссылки — только ручное открытие."""
    url = receipt_url(url)
    if url is None:
        return None
    ch = chrome(db)
    js = ("(async () => { const u = new URL(%s); if (u.origin !== location.origin) return {error:'origin'};"
          " let r; try { r = await fetch(u.href, {credentials: 'same-origin', mode: 'same-origin', redirect: 'error'}); } catch (e) { return {error:'fetch'}; }"
          " if (!r.ok || r.redirected || new URL(r.url).origin !== location.origin) return {error: r.status};"
          " const cd = r.headers.get('content-disposition') || ''; const b = new Uint8Array(await r.arrayBuffer());"
          " let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode.apply(null, b.subarray(i, i + 32768));"
          " return {data: btoa(s), cd: cd, type: r.headers.get('content-type') || ''}; })()") % json.dumps(url)
    if not ch.running():
        return None
    with ch.background_tab(APPEALS_URL) as t:
        if not t.wait("document.readyState === 'complete' && location.origin === " + json.dumps(EJ), 20):
            return None
        r = t.eval(js, timeout=120) or {}
    if r.get("error") or not r.get("data"):
        return None
    ext = ""
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", r.get("cd", ""))
    if m:
        ext = Path(m.group(1)).suffix
    if not ext:
        ext = ".pdf" if "pdf" in r.get("type", "") else ".html" if "html" in r.get("type", "") else ""
    from .monitor import safe_ext
    ext = safe_ext(ext)
    target = target.with_suffix(ext) if ext else target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(base64.b64decode(r["data"]))
    from .monitor import mark_downloaded
    mark_downloaded(target, url)
    return target


# ---------- сохранение и изменения ----------
def _link_case(db, a):
    """Только однозначная связь по официальным реквизитам, никогда первый совпавший номер."""
    from .cabinet_links import gas_candidate
    return gas_candidate(db, a)


def _for_existing(db, row, proposed):
    """Новая неоднозначность/противоречие не переводит старую запись в другое дело молча."""
    if row is not None and row["case_manual"]:
        return db.case(row["case_id"]) if row["case_id"] else None
    if row is not None and row["case_id"] and proposed is not None and proposed["id"] != row["case_id"]:
        return None
    return proposed


def relink(db, full=False):
    """Привязка обращений к делам реестра: обращения без дела (full — все, кроме связанных вручную; например,
    после добавления дел или изменения номеров). Возвращает число изменённых привязок."""
    n = 0
    q = "SELECT * FROM gas_appeals WHERE COALESCE(case_manual, 0) = 0" + ("" if full else " AND case_id IS NULL")
    for r in db.conn.execute(q).fetchall():
        c = _for_existing(db, r, _link_case(db, r))
        cid = c["id"] if c is not None else None
        if cid != r["case_id"]:
            db.conn.execute("UPDATE gas_appeals SET case_id = ? WHERE id = ?", (cid, r["id"]))
            n += 1
    db.conn.commit()
    return n


def link_manual(db, appeal_id, case_id):
    """Связать обращение с делом вручную (case_id=None — отвязать и вернуть автоматическую привязку)."""
    if db.conn.execute("SELECT id FROM gas_appeals WHERE id = ?", (appeal_id,)).fetchone() is None:
        raise ValueError("Обращение не найдено.")
    if case_id is not None and db.case(case_id) is None:
        raise ValueError("Выбранное дело не найдено.")
    if case_id is None:
        db.conn.execute("UPDATE gas_appeals SET case_id = NULL, case_manual = 0 WHERE id = ?", (appeal_id,))
        db.conn.commit()
        r = db.conn.execute("SELECT * FROM gas_appeals WHERE id = ?", (appeal_id,)).fetchone()
        c = _link_case(db, r) if r else None
        if c:
            db.conn.execute("UPDATE gas_appeals SET case_id = ? WHERE id = ?", (c["id"], appeal_id))
    else:
        db.conn.execute("UPDATE gas_appeals SET case_id = ?, case_manual = 1 WHERE id = ?", (case_id, appeal_id))
    db.conn.commit()


def _mark_deadlines(db, c, a, log):
    """Жалоба подана через ГАС — соответствующий срок в цепочке дела отмечается выполненным."""
    from . import chains as CH
    from . import deadlines as DL
    kind = "cassation" if re.search(r"кассационн", a["kind"], re.I) else "appeal" if re.search(r"апелляционн", a["kind"], re.I) else None
    if not kind:
        return
    filed = DL.parse_date(a["date"])
    ms, _ = CH.members(db, c["id"])
    from .cabinet_links import uid
    own_uid = uid(c["uid"] or "")
    own_link = c["chain_override"] or ""
    for m in ms:
        # Не закрываем сроки предположительной цепочки по сходству фамилий/номеров.
        if m["id"] != c["id"] and not ((own_uid and own_uid == uid(m["uid"] or ""))
                or (own_link.startswith("LINK:") and own_link == m["chain_override"])):
            continue
        for d in db.conn.execute("SELECT * FROM deadlines WHERE case_id = ? AND kind = ? AND done = 0", (m["id"], kind)):
            base = DL.parse_date(d["base_date"])
            if filed and base and filed >= base:
                db.conn.execute("UPDATE deadlines SET done = 1, note = ? WHERE id = ?",
                                (f"подана через ГАС «Правосудие» {a['date']} (№ {a['number']})", d["id"]))
                log.append((m["id"], f"Срок «{d['title']}» отмечен выполненным: жалоба подана {a['date']} (№ {a['number']})"))
    db.conn.commit()


def sync(db, appeals, download_files=True, quiet=False):
    """Сохраняет обращения; возвращает изменения [(номер обращения, case_id или None, текст)].
    quiet — загрузка архива: о ранее поданных обращениях не сообщается как о новых."""
    first = quiet or db.conn.execute("SELECT COUNT(*) FROM gas_appeals").fetchone()[0] == 0
    # Единожды проверяем старые автоматические связи по строгим правилам, без скачивания файлов/сроков.
    if db.get_setting("gas_link_rules_v2_checked", "0") != "1":
        relink(db, full=True)
        db.set_setting("gas_link_rules_v2_checked", "1")
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    changes = []
    for a in appeals:
        row = db.conn.execute("SELECT * FROM gas_appeals WHERE number = ?", (a["number"],)).fetchone()
        # Каждый цикл использует только текущее обращение. Вручную связанная строка
        # раньше оставляла c от предыдущего обращения — риск записи квитанции в чужую папку.
        evidence = dict(a)
        if row is not None:
            for field in ("court", "region", "case_number"):
                if not evidence.get(field):
                    evidence[field] = row[field] or ""
            if evidence.get("history") is None:
                evidence["history"] = row["history"]
        proposed = None if row is not None and row["case_manual"] else _link_case(db, evidence)
        c = _for_existing(db, row, proposed)
        cid = c["id"] if c is not None else None
        hist = a["history"]
        if hist is None and row is not None:
            hist = json.loads(row["history"] or "[]")
        hist = hist or []
        label = f"№ {a['number']} ({a['court']}{', дело № ' + a['case_number'] if a['case_number'] else ''}; {a['kind']})"
        if row is None:
            db.conn.execute(
                "INSERT INTO gas_appeals(number, reg_date, court, region, case_number, kind, status, process_id, history, "
                "case_id, first_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (a["number"], a["date"], a["court"], a["region"], a["case_number"], a["kind"], a["status"], a["process_id"],
                 json.dumps(hist, ensure_ascii=False), cid, now, now))
            if not first:
                changes.append((a["number"], cid, f"Новое обращение {label}: {a['status']}"))
            new_items = hist
        else:
            old_hist = json.loads(row["history"] or "[]")
            new_items = hist[len(old_hist):] if len(hist) > len(old_hist) else []
            if row["status"] != a["status"]:
                comment = next((h["comment"] for h in reversed(hist) if h.get("comment")), "")
                changes.append((a["number"], cid, f"{label}: статус «{row['status']}» → «{a['status']}»"
                                + (f". {comment}" if comment else "")))
            elif new_items and old_hist:
                changes.append((a["number"], cid, f"{label}: " + "; ".join(h["status"] for h in new_items)))
            db.conn.execute("UPDATE gas_appeals SET status = ?, history = ?, case_id = ?, court = ?, "
                            "region = ?, case_number = ?, kind = ?, updated_at = ? WHERE id = ?",
                            (a["status"], json.dumps(hist, ensure_ascii=False), cid, evidence["court"], evidence["region"],
                             evidence["case_number"], a["kind"], now if (row["status"] != a["status"] or new_items) else row["updated_at"],
                             row["id"]))
        db.conn.commit()
        if c is not None:
            log = []
            _mark_deadlines(db, c, a, log)
            for case_id, text in log:
                db.add_change(case_id, text, "Процессуальный срок")
        if download_files and new_items and (not first or _recent(a["date"])):
            _save_files(db, a, c, new_items)
    for number, cid, text in changes:
        appeal = db.conn.execute("SELECT id FROM gas_appeals WHERE number = ?", (number,)).fetchone()
        db.conn.execute("INSERT INTO gas_log(appeal_id, detected_at, text) VALUES (?,?,?)",
                        (appeal["id"] if appeal else None, now, text))
        if cid:
            db.add_change(cid, text, KIND)
    db.conn.commit()
    return changes


def _recent(d, days=30):
    from . import deadlines as DL
    x = DL.parse_date(d)
    return bool(x and (datetime.now().date() - x).days <= days)


def _save_files(db, a, c, items):
    """Квитанции об отправке и протоколы проверки подписи — в папку дела (подпапка «ГАС Правосудие»)."""
    from .monitor import case_folder, safe_name
    try:
        folder = (case_folder(c) / "ГАС Правосудие") if c is not None else files_dir() / safe_name(a["number"])
    except Exception:  # noqa
        folder = files_dir() / safe_name(a["number"])
    for h in items:
        for f in h.get("files", []):
            if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not re.match(r"Квитанция|Протокол проверки", f["name"]):
                continue
            url = receipt_url(f.get("url"))
            if not url:
                continue  # неподтверждённая ссылка остаётся доступной пользователю в истории
            name = safe_name(f"{a['date'][:10]} {a['number']} {f['name']}")[:150]
            try:
                download(db, url, folder / name)
            except Exception:  # noqa — файл можно открыть на сайте
                pass


def refresh(db, pages=10, cfg=None, status=None, archive_years=None):
    """Полный цикл: поиск в разделе «Обращения» и сохранение. Обычное обновление — за последние шесть месяцев;
    archive_years — загрузка архива за указанное число лет (по шестимесячным периодам).
    Возвращает (изменения, причина неудачи или None)."""
    plist = periods(archive_years) if archive_years else None
    appeals, problem = fetch_appeals(db, pages, plist, cfg, status)
    if problem and not appeals:
        return [], problem
    changes = sync(db, appeals, quiet=bool(archive_years))
    if not problem:
        db.set_setting("gas_last", datetime.now().strftime("%Y-%m-%d %H:%M"))
        if archive_years:
            db.set_setting("gas_archive_done", datetime.now().strftime("%Y-%m-%d"))
    return changes, problem


# ---------- обращение граждан (59-ФЗ): заполнение формы ----------
FILL_JS = r"""(async (d) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const report = [];
  const setVal = (el, v) => {
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, v);
    el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true}));
  };
  const norm = s => (s || '').toLowerCase().replace(/ё/g, 'е').replace(/(^|\s)г\.\s*/g, '$1города ').replace(/[«»"().,]/g, ' ').replace(/\s+/g, ' ').trim();
  const pick = (sel, text) => {
    const want = norm(text); if (!want) return null;
    const ws = want.split(' ');
    let best = null, score = 0;
    for (const o of sel.options) {
      const n = norm(o.textContent); if (!n || n === '—') continue;
      if (n === want) return o;
      const ns = n.split(' ');
      const s = ws.filter(w => ns.includes(w)).length + (ns[0] === ws[0] ? 2 : 0);
      if (s > score) { score = s; best = o; }
    }
    return score >= 3 ? best : null;
  };
  const btn = re => Array.from(document.querySelectorAll('button')).find(b => re.test(b.textContent));
  // получатель
  if (d.region) {
    const open = btn(/Выбрать получателя/); if (open) { open.click(); await sleep(600); }
    const reg = document.querySelector('#currentRegion');
    if (reg) {
      const o = pick(reg, d.region);
      if (o) {
        setVal(reg, o.value); report.push('регион: ' + o.textContent.trim());
        let court = null;
        for (let i = 0; i < 30; i++) {
          const cs = document.querySelector('#currentCourt');
          if (cs && cs.options.length > 1) { court = pick(cs, d.court); if (court) { setVal(cs, court.value); break; } }
          await sleep(300);
        }
        if (court) {
          report.push('получатель: ' + court.textContent.trim());
          const save = Array.from(document.querySelectorAll('.modal-footer button')).find(b => /Сохранить/.test(b.textContent));
          if (save) { save.click(); await sleep(400); }
        } else report.push('!получатель не найден в списке — выберите его в открытом окне');
      } else report.push('!регион не найден — выберите получателя вручную');
    } else report.push('!окно выбора получателя не открылось');
  }
  const set = (id, v, label) => { const el = document.getElementById(id); if (el && v != null && v !== '') { setVal(el, v); report.push(label); } };
  if (d.address) {             // почтовый адрес из профиля: фактический или адрес регистрации
    const a = document.getElementById('addressType');
    if (a && Array.from(a.options).some(o => o.value === d.address)) {
      setVal(a, d.address); report.push(d.address === 'addressActual' ? 'адрес: фактический' : 'адрес: регистрации');
    }
  }
  set('subject', d.subject, 'тема');
  set('text', d.text, 'текст обращения');
  if (d.response) {
    const b = document.querySelector('button[name="response"][value="' + d.response + '"]');
    if (b) { b.click(); report.push('способ ответа'); }
  }
  return report;
})"""


def fill_letter(db, data, cfg=None, status=None):
    """Заполнение формы «Обращения граждан» в окне ГАС «Правосудие». data: region, court, subject, text,
    response ('email'|'post'), files [пути]. Возвращает перечень выполненного; «!» — что сделать вручную."""
    ch = chrome(db)
    with _hold(ch, "подача обращения в ГАС «Правосудие»"):
        return _fill_letter(ch, data, cfg, status)


def _fill_letter(ch, data, cfg, status):
    if not ch.running():
        if cfg and cfg.get("method") == "password" and cfg.get("password"):
            ch.launch(APPEALS_URL)
        else:
            raise RuntimeError("Окно ГАС «Правосудие» не открыто: нажмите «Открыть ГАС «Правосудие» и войти».")
    with ch.tab(EJ, LETTERS_URL) as t:
        # состояние входа определяется на свежезагруженной странице (открытая вкладка могла устареть)
        t.navigate(LETTERS_URL)
        t.wait("document.getElementById('subject') || document.querySelector('button.esiaLogin') || "
               "/Авторизация пользователя/.test(document.body.innerText)", 40)
        st = t.eval(LOGGED_JS) or {}
        if not st.get("loggedIn") and cfg and cfg.get("method") == "password" and cfg.get("password"):
            ok, msg = login_loop(t, dict(cfg, interactive=True), status, timeout=300, start_url=LETTERS_URL)
            if not ok:
                snapshot(t, "форма обращения — вход не выполнен")
                raise RuntimeError(f"Вход в ГАС «Правосудие» не выполнен: {msg}")
            st = t.eval(LOGGED_JS) or {}
        if not st.get("loggedIn"):
            snapshot(t, "форма обращения — вход не определён")
            raise RuntimeError("Вход в ГАС «Правосудие» не выполнен: нажмите «Открыть ГАС «Правосудие» и войти» и повторите.")
        t.navigate(LETTERS_URL)
        if not t.wait("document.getElementById('subject') && document.getElementById('text')", 30):
            raise RuntimeError("Форма «Обращения граждан» не загрузилась.")
        payload = {k: data.get(k, "") for k in ("region", "court", "subject", "text", "response", "address")}
        if letter_length(payload["text"]) > LETTER_MAX:
            raise RuntimeError(f"Текст обращения длиннее {LETTER_MAX} знаков ({letter_length(payload['text'])}): "
                               "сократите его или перенесите полный текст во вложение.")
        payload["subject"] = clean_subject(payload["subject"]) or subject_from_text(payload["text"])
        report = t.eval(f"{FILL_JS}({json.dumps(payload, ensure_ascii=False)})", timeout=60) or []
        files = [str(Path(f)) for f in data.get("files") or [] if str(f).strip()]
        if files:
            report += _attach(t, files)
        t.call("Page.bringToFront")
        from .cdp import handoff
        handoff(t, "обращение в ГАС «Правосудие» ждёт отправки")     # до отправки или закрытия вкладки
        return report


LETTER_MAX = 5000            # ограничение поля «Содержание обращения» на сайте


def letter_length(text):
    """Длина текста так, как её считает сайт (перевод строки — два знака: CR LF)."""
    return len((text or "").replace("\r\n", "\n").replace("\n", "\r\n"))


def letter_short_text(text, subject, attachment_name):
    """Краткий текст для формы, когда полный текст обращения прикладывается файлом."""
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    tail = [x for x in lines[-3:] if re.search(r"(?i)представитель|заявитель|подпись|\d{4}\s*г|«\d+»|^[А-ЯЁ]\.\s*[А-ЯЁ]\.", x)]
    body = (f"{subject}.\n\nПолный текст обращения изложен в приложенном файле «{attachment_name}» "
            f"(в поле формы не помещается: ограничение сайта — {LETTER_MAX} знаков). Прошу рассмотреть обращение "
            "в полном объёме по тексту приложенного файла.")
    return body + ("\n\n" + "\n".join(tail) if tail else "")


def letter_docx(text, path):
    """Полный текст обращения — в документ Word (Times New Roman 12)."""
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    st = doc.styles["Normal"]; st.font.name = "Times New Roman"; st.font.size = Pt(12)
    for line in (text or "").splitlines():
        doc.add_paragraph(line)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return Path(path)


SEND_JS = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const form = () => location.origin === 'https://ej.sudrf.ru' && location.pathname === '/letters/' &&
    !!document.getElementById('subject') && !!(document.getElementById('text') || {}).value;
  const uncertain = () => ({ok:false, uncertain:true,
    error:'\u041e\u0442\u043f\u0440\u0430\u0432\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0438\u0441\u0442\u043e\u0440\u0438\u044e \u043e\u0431\u0440\u0430\u0449\u0435\u043d\u0438\u0439; \u043d\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0439\u0442\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0443 \u0434\u043e \u0441\u0432\u0435\u0440\u043a\u0438.'});
  if (!form()) return {ok:false, uncertain:false, error:'\u041e\u0444\u0438\u0446\u0438\u0430\u043b\u044c\u043d\u0430\u044f \u0437\u0430\u043f\u043e\u043b\u043d\u0435\u043d\u043d\u0430\u044f \u0444\u043e\u0440\u043c\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430.'};
  const buttons = Array.from(document.querySelectorAll('button')).filter(b =>
    !b.closest('.modal') && /^\s*\u041e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c\s*$/.test(b.textContent) &&
    !b.disabled && b.getAttribute('aria-disabled') !== 'true' && b.getClientRects().length);
  if (buttons.length !== 1 || !form())
    return {ok:false, uncertain:false, error:'\u041a\u043d\u043e\u043f\u043a\u0430 \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0438 \u043d\u0435 \u043e\u0434\u043d\u043e\u0437\u043d\u0430\u0447\u043d\u0430; \u043d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u043e.'};
  const before = location.href;
  buttons[0].click();
  for (let i=0; i<120; i++) {
    await sleep(500);
    // A redirect, missing form, error, or generic notification is not a
    // receipt bound to this submission. No new submit is attempted.
    if (location.href !== before || !form()) return uncertain();
    const errs = Array.from(document.querySelectorAll('.has-error .help-block, .alert-danger, .text-danger'))
      .map(e => e.innerText.trim()).filter(Boolean);
    if (errs.length) return uncertain();
    const note=(document.getElementById('notification-container') || {}).innerText || '';
    const msg=Array.from(document.querySelectorAll('.alert-success, .modal-body')).map(e=>e.innerText.trim()).join(' ');
    if ((note+' '+msg).trim()) return uncertain();
  }
  return uncertain();
})()"""


def send_letter(db):
    """Нажать «Отправить» в заполненной форме «Обращения граждан» (вкладка, заполненная fill_letter)."""
    ch = chrome(db)
    if not ch.running():
        raise RuntimeError("Окно ГАС «Правосудие» закрыто — заполните форму заново.")
    with _hold(ch, "подача обращения в ГАС «Правосудие»"), ch.tab(LETTERS_URL) as t:
        if not t.eval("location.origin === 'https://ej.sudrf.ru' && location.pathname === '/letters/' && "
                      "!!document.getElementById('subject') && !!(document.getElementById('text') || {}).value"):
            raise RuntimeError("Заполненная форма обращения не найдена — заполните её заново.")
        try:
            res = t.eval(SEND_JS, timeout=90)
        except Exception as ex:
            raise RuntimeError("\u041e\u0442\u043f\u0440\u0430\u0432\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0438\u0441\u0442\u043e\u0440\u0438\u044e \u043e\u0431\u0440\u0430\u0449\u0435\u043d\u0438\u0439; \u043d\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0439\u0442\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0443 \u0434\u043e \u0441\u0432\u0435\u0440\u043a\u0438.") from ex
        if isinstance(res, dict) and res.get("ok") is False and res.get("uncertain") is False:
            raise RuntimeError(res.get("error") or "\u0424\u043e\u0440\u043c\u0430 \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0438 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430.")
        # No verified operation-bound receipt fixture currently exists.
        # Even a driver-provided generic ok=True cannot confirm registration.
        raise RuntimeError("\u041e\u0442\u043f\u0440\u0430\u0432\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0438\u0441\u0442\u043e\u0440\u0438\u044e \u043e\u0431\u0440\u0430\u0449\u0435\u043d\u0438\u0439; \u043d\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0439\u0442\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0443 \u0434\u043e \u0441\u0432\u0435\u0440\u043a\u0438.")


LETTER_EXT = {".pdf", ".rtf", ".doc", ".docx", ".xls", ".xlsx", ".odt", ".jpg", ".jpeg", ".png"}
LETTER_MAX_MB = 30
SUBJECT_MAX = 250
DOC_WORDS = r"ЖАЛОБА|ЗАЯВЛЕНИЕ|ОБРАЩЕНИЕ|ПРЕДЛОЖЕНИЕ|ХОДАТАЙСТВО|ЗАПРОС"


def clean_subject(s):
    """«ЖАЛОБАна нарушение…» (склеено при вставке из Word) -> «Жалоба на нарушение…»; без переводов строк."""
    s = re.sub(r"\s+", " ", s or "").strip()
    s = re.sub(rf"^({DOC_WORDS})(?=[а-яёa-z0-9«(])", r"\1 ", s)
    s = re.sub(rf"^({DOC_WORDS})\b", lambda m: m.group(1).capitalize(), s)
    return s[:SUBJECT_MAX].rstrip()


def subject_from_text(text):
    """Тема из текста обращения: наименование документа («ЖАЛОБА») и следующая за ним строка («на нарушение …»)."""
    lines = [x.strip() for x in (text or "").splitlines()]
    for i, line in enumerate(lines):
        m = re.fullmatch(rf"({DOC_WORDS})\.?", line)
        if m:
            nxt = next((x for x in lines[i + 1:] if x), "")
            if nxt and not re.match(r"(?i)^(прошу|на основании)", nxt):
                return clean_subject(f"{m.group(1)} {nxt}")
            return clean_subject(m.group(1))
    return ""


def letter_file_problem(path):
    """Причина, по которой сайт не примет файл, или ''."""
    p = Path(path)
    if not p.exists():
        return "файл не найден"
    if p.suffix.lower() not in LETTER_EXT:
        return "формат не принимается сайтом (допустимы: " + ", ".join(sorted(x[1:] for x in LETTER_EXT)) + ")"
    if p.stat().st_size > LETTER_MAX_MB * 1024 * 1024:
        return f"размер больше {LETTER_MAX_MB} МБ"
    return ""


ATTACH_OPEN_JS = r"""(() => {
  const inModal = el => !!el.closest('.modal');
  const b = Array.from(document.querySelectorAll('button')).find(x => !inModal(x) && /^\s*Добавить файл\s*$/.test(x.textContent));
  if (!b) return false; b.click(); return true;
})()"""
MODAL_JS = "document.querySelector('.modal input[name=\"comment\"]')"
FILE_INPUT_JS = ("Array.from(document.querySelectorAll('.modal input[type=file]'))"
                 ".find(i => !/\\.sig/.test(i.getAttribute('accept') || '')) || null")
ATTACH_FINISH_JS = r"""(async (d) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const setVal = (el, v) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, v);
    el.dispatchEvent(new Event('input', {bubbles: true})); el.dispatchEvent(new Event('change', {bubbles: true}));
  };
  const modal = () => document.querySelector('.modal input[name="comment"]') ? document.querySelector('.modal-content') : null;
  for (let i = 0; i < 40 && modal() && !modal().innerText.includes(d.name); i++) await sleep(250);
  if (!modal()) return {ok: false, error: 'окно «Добавить файл» закрылось'};
  if (!modal().innerText.includes(d.name)) return {ok: false, error: 'сайт не показал выбранный файл'};
  const c = modal().querySelector('input[name="comment"]');
  setVal(c, d.comment); await sleep(200);
  const add = Array.from(modal().querySelectorAll('.modal-footer button')).find(b => /^\s*Добавить\s*$/.test(b.textContent));
  if (!add) return {ok: false, error: 'нет кнопки «Добавить»'};
  add.click();
  for (let i = 0; i < 240 && modal(); i++) await sleep(250);          // загрузка файла на сайт — до минуты
  if (modal()) {
    const err = Array.from(modal().querySelectorAll('.help-block')).map(e => e.innerText.trim()).filter(Boolean).join('; ');
    return {ok: false, error: err || 'файл не загрузился за минуту'};
  }
  return {ok: true};
})"""
CLOSE_MODAL_JS = r"""(() => { const m = document.querySelector('.modal-content'); if (!m) return;
  const b = Array.from(m.querySelectorAll('.modal-footer button')).find(x => /Отменить/.test(x.textContent))
            || m.querySelector('button.close'); if (b) b.click(); })()"""


def file_comment(path):
    """Описание файла для сайта: имя файла без расширения («3. Копия жалобы … от 14.07.2026»)."""
    return re.sub(r"\s+", " ", Path(path).stem.replace("_", " ")).strip()[:200] or "Приложение"


def _attach(t, files):
    """Прикрепление файлов к обращению. На сайте кнопка «Добавить файл» открывает окно: в нём выбирается файл,
    заполняется обязательное поле «Описание» и нажимается «Добавить» — так для каждого файла."""
    import time
    done = []
    for f in files:
        name = Path(f).name
        bad = letter_file_problem(f)
        if bad:
            done.append(f"!файл «{name}» не прикреплён: {bad}")
            continue
        try:
            if not t.eval(ATTACH_OPEN_JS) or not t.wait(MODAL_JS, 10):
                done.append(f"!файл «{name}» не прикреплён — не открылось окно «Добавить файл»")
                continue
            r = t.call("Runtime.evaluate", expression=FILE_INPUT_JS, returnByValue=False)
            oid = (r.get("result") or {}).get("objectId")
            if not oid:
                t.eval(CLOSE_MODAL_JS)
                done.append(f"!файл «{name}» не прикреплён — в окне нет поля выбора файла")
                continue
            t.call("DOM.setFileInputFiles", files=[str(f)], objectId=oid)
            res = t.eval(f"{ATTACH_FINISH_JS}({json.dumps({'name': name, 'comment': file_comment(f)}, ensure_ascii=False)})",
                         timeout=90) or {}
            if res.get("ok"):
                done.append(f"файл: {name}")
            else:
                t.eval(CLOSE_MODAL_JS)
                done.append(f"!файл «{name}» не прикреплён: {res.get('error') or 'ошибка сайта'}")
            time.sleep(0.4)
        except Exception as ex:  # noqa
            try:
                t.eval(CLOSE_MODAL_JS)
            except Exception:  # noqa
                pass
            done.append(f"!файл «{name}» не прикреплён ({ex})")
    return done
