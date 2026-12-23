"""Инструменты КонсультантПлюс для Claude: общие для отдельного коннектора «consultant» (CourtMonitor.exe
--mcp-consultant) и для инструментов consultant_* в коннекторе «court-monitor».

Источники:
    local  - КонсультантПлюс на флешке (kplus_local.py, окно CONS.exe; без интернета);
    online - КонсультантПлюс онлайн через браузер ego (kplus_online.py; нужен вход пользователя в ego);
    api    - API КонсультантПлюс (consultant.py, gRPC; нужны логин, пароль и файлы .proto).
Режим auto перебирает источники в порядке из настройки cons_auto_order (по умолчанию: флешка, онлайн, API) и берёт
первый сработавший.
"""
import json
import re
from pathlib import Path

SOURCES = ("local", "online", "api")
DEFAULT_ORDER = ("local", "online", "api")
SOURCE_NAMES = {"local": "КонсультантПлюс на флешке", "online": "КонсультантПлюс онлайн (ego)", "api": "API КонсультантПлюс"}
MAX_TEXT = 60000


def _cut(text, limit=MAX_TEXT):
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f"\n…[текст сокращён: показано {limit} из {len(text)} знаков]"


def _setting(db, key, default=""):
    try:
        return (db.get_setting(key, "") if db is not None else "") or default
    except Exception:  # noqa — нет базы
        return default


def order(db, source=None, allowed=None) -> list:
    """Порядок источников для запроса: явно указанный источник - только он; auto - по настройке.
    allowed - источники коннектора (у «consultant-flash» только флешка, у «consultant» - онлайн и API)."""
    allowed = list(allowed or SOURCES)
    if source in SOURCES:
        if source not in allowed:
            raise ValueError(f"источник {source} в этом коннекторе недоступен (доступны: {', '.join(allowed)})")
        return [source]
    from . import consultant as C
    m = C.mode(db)
    if m in allowed and len(allowed) == len(SOURCES):
        return [m]
    raw = _setting(db, "cons_auto_order", ",".join(DEFAULT_ORDER))
    out = [x.strip() for x in raw.split(",") if x.strip() in SOURCES]
    out = [x for x in (out or list(DEFAULT_ORDER)) if x in allowed]
    return out or [x for x in DEFAULT_ORDER if x in allowed]


# ---------------------------------------------------------------- последний список результатов
def _last_file(scope="") -> Path:
    """Последний список результатов - у каждого коннектора свой (scope), чтобы номера index не путались."""
    from .paths import app_dir
    d = app_dir() / "consultant"
    d.mkdir(parents=True, exist_ok=True)
    return d / (f"last_search_{scope}.json" if scope else "last_search.json")


def save_last(source, query, section, docs, scope=""):
    from . import pilot_integrations as PI
    PI.require_real()
    data = {"source": source, "query": query, "section": section,
            "items": [{"index": d.index, "bank": d.bank, "num": d.num, "label": d.label, "title": d.title}
                      for d in docs]}
    try:
        _last_file(scope).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def load_last(scope="") -> dict:
    from . import pilot_integrations as PI
    PI.require_real()
    try:
        return json.loads(_last_file(scope).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _fragments(text, needle, width=1500, limit=8):
    out, low = [], text.lower()
    words = [w for w in re.split(r"\s+", (needle or "").lower().strip()) if w]
    n = (needle or "").lower().strip()
    pos, retried = 0, False
    while n and len(out) < limit:
        i = low.find(n, pos)
        if i < 0 and len(words) > 1 and not out and not retried:   # фраза целиком не найдена - ищем по самому длинному слову
            n, retried = max(words, key=len), True
            continue
        if i < 0:
            break
        a, b = max(0, i - width // 2), min(len(text), i + width // 2)
        out.append(("…" if a else "") + text[a:b] + ("…" if b < len(text) else ""))
        pos = b
    return out


# ---------------------------------------------------------------- обработчики
def t_search(db, a):
    from . import pilot_integrations as PI
    PI.require_real()
    from . import consultant as C
    query = (a.get("query") or "").strip()
    if not query:
        raise ValueError("пустой запрос")
    section = a.get("section") or "all"
    limit = max(1, min(int(a.get("limit") or 10), 100))
    errors, docs, used, total = [], [], None, None
    for src in order(db, a.get("source"), a.get("_allowed")):
        try:
            if src == "local":
                from . import kplus_local as KL
                docs = [C.from_local(it) for it in KL.KPlus(db).search(query, section, limit)]
            elif src == "online":
                from . import kplus_online as KO
                docs, total = KO.Online().search(query, section, limit)
            else:
                docs = C.search(C.settings(db), query, limit=limit, quotes=a.get("quotes", True) is not False,
                                contents=bool(a.get("contents")))
            used = src
            break
        except Exception as ex:  # noqa — следующий источник
            errors.append(f"{SOURCE_NAMES[src]}: {ex}")
    if used is None:
        raise RuntimeError(" ".join(errors) or "КонсультантПлюс недоступен")
    save_last(used, query, section, docs, a.get("_scope", ""))
    out = {"query": query, "source": used, "section": section, "found": len(docs),
           "documents": [d.as_dict(quotes=a.get("quotes", True) is not False) for d in docs]}
    if total is not None:
        out["total"] = total
    if errors:
        out["skipped"] = errors
    out["note"] = {
        "local": "КонсультантПлюс на флешке. index - номер для consultant_open; annotation - аннотация практики; "
                 "в title после перевода строки - источник и редакция.",
        "online": "КонсультантПлюс онлайн. index - номер для consultant_open (или bank + doc_num); title - название и "
                  "редакция; annotation - аннотация практики (категория спора, требования, обстоятельства, решение); "
                  "contents_item - найденная статья (label - её метка); quotes - фрагменты с найденными словами. "
                  "Раздел выбирается section.",
        "api": "API КонсультантПлюс: title содержит действующую редакцию; quotes - фрагменты (par - номер абзаца). "
               "Разделы в API не выбираются."}[used]
    return out


def _target(a):
    """Что открыть: bank + doc_num явно, иначе index из последнего списка. -> (источник, bank, num, label, title)."""
    if a.get("bank") and a.get("doc_num"):
        if "online" not in (a.get("_allowed") or SOURCES):
            raise ValueError("документ по bank + doc_num открывается в онлайн-версии; на флешке - по index из поиска")
        return "online", a["bank"], int(a["doc_num"]), a.get("label"), ""
    last = load_last(a.get("_scope", ""))
    idx = int(a.get("index") or 1)
    it = next((x for x in last.get("items") or [] if x.get("index") == idx), None)
    src = last.get("source") or "local"
    if src == "local":
        return "local", None, None, None, (it or {}).get("title", "")
    if it is None:
        raise ValueError(f"в последнем списке нет документа № {idx} - повторите consultant_search")
    if src == "api":
        src = "online"                 # текст документа из списка API открывается в онлайн-версии
    return src, it["bank"], it["num"], it.get("label"), it.get("title", "")


def t_open(db, a):
    from . import pilot_integrations as PI
    PI.require_real()
    src, bank, num, label, title = _target(a)
    if src == "local":
        from . import kplus_local as KL
        doc = KL.KPlus(db).open_result(a.get("index") or 1, expect=a.get("expect"),
                                       keep_open=bool(a.get("keep_open")))
        text = doc.pop("text", "")
        res = dict(doc, source="local", length=len(text))
        if a.get("article"):
            res["article_text"] = KL.extract_article(text, a["article"]) or f"статья {a['article']} в документе не найдена"
    else:
        from . import kplus_online as KO
        o = KO.Online()
        res = {"source": "online", "bank": bank, "doc_num": num, "title": title or o.title(bank, num),
               "link": o.link(bank, num, label)}
        if a.get("article"):
            art, name = o.article_text(bank, num, a["article"])
            res["heading"] = name
            res["article_text"] = art if art is not None else f"статья {a['article']} в документе не найдена"
            if not a.get("find"):
                return res
        doc = o.document(bank, num, label, max_chars=int(a.get("max_chars") or KO.MAX_CHARS))
        text = doc.pop("text", "")
        res.update(doc, length=len(text))
        if doc.get("truncated"):
            res["note"] = "документ большой: загружено начало - для кодекса укажите article или find"
    if a.get("find"):
        res["fragments"] = _fragments(text, a["find"])
    if not a.get("article") and not a.get("find"):
        res["text"] = _cut(text, int(a.get("max_text") or MAX_TEXT))
    return res


def t_article(db, a):
    from . import pilot_integrations as PI
    PI.require_real()
    errors = []
    srcs = [s for s in order(db, a.get("source"), a.get("_allowed")) if s in ("local", "online")]
    if not srcs:
        raise ValueError("статья кодекса берётся из КонсультантПлюс на флешке или онлайн")
    for src in srcs:
        try:
            if src == "local":
                from . import kplus_local as KL
                return dict(KL.KPlus(db).article(a.get("code") or "", a.get("article") or "",
                                                 keep_open=bool(a.get("keep_open"))), source="local")
            from . import kplus_online as KO
            return KO.Online().article(a.get("code") or "", a.get("article") or "")
        except Exception as ex:  # noqa
            errors.append(f"{SOURCE_NAMES[src]}: {ex}")
    raise RuntimeError(" ".join(errors))


def t_contents(db, a):
    from . import pilot_integrations as PI
    PI.require_real()
    from . import kplus_online as KO
    src, bank, num, _label, title = _target(a)
    if src == "local":
        raise ValueError("оглавление доступно для документов онлайн-версии: повторите поиск с source=online")
    titles = KO.Online().contents(bank, num)
    flt = (a.get("filter") or "").lower()
    items = [{"p": t.get("p"), "name": (t.get("name") or "").strip()} for t in titles
             if not flt or flt in (t.get("name") or "").lower()]
    return {"bank": bank, "doc_num": num, "title": title, "count": len(items), "contents": items[:1000]}


def t_launch(db, a):
    """Запуск приложения КонсультантПлюс с флешки и выбор в его стартовом окне."""
    from . import pilot_integrations as PI
    PI.require_real()
    from . import kplus_local as KL
    mode = a.get("mode") or "online"
    if mode not in KL.LAUNCHER_BUTTONS:
        raise ValueError("mode: online, local или update")
    if mode == "online":
        from . import kplus_online as KO
        st = KO.status()
        if st.get("logged_in"):
            return {"mode": mode, "done": True, "already": True, "host": st.get("host"),
                    "note": "онлайн-версия уже открыта (вход по флешке действует)"}
        o = KO.Online()
        o.tab()                              # без сеанса нажимает «Перейти в онлайн-версию» и ждёт входа
        return {"mode": mode, "done": True, "host": o.origin}
    if mode == "local":
        h = KL.KPlus(db).ensure()            # при стартовом окне выбирает «Перейти в локальную версию»
        return {"mode": mode, "done": bool(h), "window": KL._W().text(h) if h else ""}
    ok = KL.launcher_choose("update", db)
    return {"mode": mode, "done": ok,
            "note": "пополнение баз через интернет запущено в окне КонсультантПлюс; дата последнего пополнения - "
                    "consultant_status (local.last_update)" if ok else "стартовое окно КонсультантПлюс не появилось"}


def t_status(db, a):
    from . import pilot_integrations as PI
    if PI.active():
        allowed = a.get("_allowed") or SOURCES
        return {"simulated": True, "note": PI.NOTICE,
                **{src: {"available": False, "simulated": True, "note": PI.NOTICE} for src in allowed if src in SOURCES}}
    from . import consultant as C
    allowed = a.get("_allowed") or SOURCES
    st = {}
    if "local" in allowed:
        from . import kplus_local as KL
        st["local"] = KL.status(db)
    if "api" in allowed:
        cfg = C.settings(db)
        st["api"] = {"configured": cfg.configured, "proto": C.proto_state(cfg.proto_dir) if cfg.proto_dir else ""}
    if "online" in allowed and a.get("online", True) is not False:
        from . import kplus_online as KO
        st["online"] = KO.status()
    st["auto_order"] = order(db, None, allowed)
    return st


def t_methods(db, a):
    from . import pilot_integrations as PI
    PI.require_real()
    from . import consultant as C
    return {"methods": C.methods(C.settings(db), with_fields=a.get("fields", True) is not False)}


def t_call(db, a):
    from . import pilot_integrations as PI
    PI.require_real()
    from . import consultant as C
    req = a.get("request") or {}
    if isinstance(req, str):
        req = json.loads(req) if req.strip() else {}
    res = C.call(C.settings(db), a.get("method") or "", req, limit=min(int(a.get("limit") or 20), 200))
    text = json.dumps(res, ensure_ascii=False)
    if len(text) > MAX_TEXT:
        return {"method": a.get("method"), "truncated": True, "responses_json": _cut(text)}
    return {"method": a.get("method"), "responses": res}


# ---------------------------------------------------------------- описание инструментов
def _s(props, req=()):
    return {"type": "object", "properties": props, "required": list(req)}


S = {"type": "string"}
I = {"type": "integer"}
B = {"type": "boolean"}
SECTION = dict(S, enum=["all", "law", "admin", "court", "consult", "forms"],
               description="раздел: all - все, law - законодательство, admin - административная практика, court - "
                           "судебная практика, consult - консультации, forms - формы документов")
SOURCE = dict(S, enum=["auto", "local", "online", "api"],
              description="auto - по порядку из настройки (по умолчанию флешка, онлайн, API); local - КонсультантПлюс "
                          "на флешке без интернета (окно КонсультантПлюс на несколько секунд выходит на передний план); "
                          "online - КонсультантПлюс онлайн через браузер ego (без окон на экране); api - API")
TARGET = {"index": dict(I, description="номер документа в последнем списке consultant_search"),
          "bank": dict(S, description="банк документа (LAW, ARB, PBI…) - вместе с doc_num вместо index (онлайн)"),
          "doc_num": dict(I, description="номер документа в банке (онлайн)"),
          "label": dict(I, description="метка (dst) фрагмента документа (онлайн)")}

TOOLS = [
    ("consultant_search", "Поиск в СПС КонсультантПлюс (быстрый поиск): нормы и кодексы в действующей редакции, "
                          "постановления Пленумов, судебная практика с аннотациями, консультации, формы. Возвращает "
                          "документы с названием и редакцией, банком и номером, фрагменты с найденными словами. "
                          "Используй для проверки норм, редакций и реквизитов перед подготовкой процессуальных документов.",
     _s({"query": dict(S, description="текст запроса, например: ст. 236 ТК РФ компенсация за задержку"),
         "section": SECTION, "source": SOURCE,
         "limit": dict(I, description="сколько документов вернуть (по умолчанию 10, не больше 100)"),
         "quotes": dict(B, description="фрагменты текста (по умолчанию да)"),
         "contents": dict(B, description="запросить элемент оглавления документа (API)")}, ["query"]),
     t_search, True),
    ("consultant_open", "Текст документа из последнего списка consultant_search (index) либо по bank + doc_num "
                        "(онлайн). Для кодексов и больших документов укажи article (только эта статья) или find "
                        "(фрагменты вокруг слов). У судебных актов онлайн-версия даёт и краткий пересказ (brief).",
     _s(dict(TARGET, expect=dict(S, description="часть названия документа - для сверки (флешка)"),
             article=dict(S, description="номер статьи, например 81 или 19.1"),
             find=dict(S, description="слова, вокруг которых вернуть фрагменты текста"),
             max_text=dict(I, description="предел текста в ответе, знаков (по умолчанию 60000)"),
             keep_open=dict(B, description="оставить документ открытым в КонсультантПлюс (флешка)"))),
     t_open, True),
    ("consultant_article", "Текст статьи кодекса в действующей редакции (code - ТК, ГК, ГПК, АПК, КАС, КоАП, УК, УПК, "
                           "СК, ЖК, НК, ЗК, БК …; article - номер статьи) с отметками об изменениях и редакцией кодекса.",
     _s({"code": S, "article": S, "source": dict(S, enum=["auto", "local", "online"]), "keep_open": B},
        ["code", "article"]), t_article, True),
    ("consultant_contents", "Оглавление документа онлайн-версии (разделы, главы, статьи с номерами абзацев p): по index "
                            "из последнего списка или bank + doc_num; filter - отбор заголовков по словам.",
     _s(dict(TARGET, filter=S)), t_contents, True),
    ("consultant_status", "Состояние источников КонсультантПлюс: флешка (найдена ли, запущен ли, дата пополнения), "
                          "онлайн через ego (выполнен ли вход), API (настроен ли), порядок режима auto.",
     _s({"online": dict(B, description="проверять онлайн-версию (по умолчанию да)")}), t_status, True),
    ("consultant_launch", "Приложение КонсультантПлюс с флешки (E:\\Consultant\\CONS.exe): запустить и выбрать в его "
                          "стартовом окне mode=online - «Перейти в онлайн-версию» (вход в онлайн-версию по ключу флешки, "
                          "без логина и пароля; открывается в ego), local - «Перейти в локальную версию», update - "
                          "«Обновить локальную версию через интернет».",
     _s({"mode": dict(S, enum=["online", "local", "update"])}), t_launch, False),
    ("consultant_methods", "Методы API КонсультантПлюс из файлов описания (.proto) и поля их запросов - чтобы вызвать "
                           "метод, кроме быстрого поиска, через consultant_call.",
     _s({"fields": B}), t_methods, True),
    ("consultant_call", "Вызов любого метода API КонсультантПлюс (из consultant_methods): method - например "
                        "ConsultPb.ConsExt/QuickSearchExt, request - поля запроса (как в .proto).",
     _s({"method": S, "request": {"type": "object"}, "limit": I}, ["method"]), t_call, True),
]


# ---------------------------------------------------------------- наборы инструментов для коннекторов
def _bound(fn, scope, allowed):
    def run(db, a):
        return fn(db, dict(a or {}, _scope=scope, _allowed=list(allowed)))
    run.__name__ = fn.__name__
    return run


def tools_for(scope, allowed):
    """Инструменты для коннектора с ограниченным набором источников: схема без недоступных источников и
    инструментов, обработчики получают свой список последних результатов (scope) и допустимые источники."""
    allowed = [x for x in SOURCES if x in allowed]
    out = []
    for name, desc, schema, fn, ro in TOOLS:
        if name in ("consultant_contents",) and "online" not in allowed:
            continue
        if name in ("consultant_methods", "consultant_call") and "api" not in allowed:
            continue
        if name == "consultant_launch" and "local" not in allowed:
            continue
        sch = json.loads(json.dumps(schema))
        props = sch.get("properties", {})
        if "source" in props:
            if len(allowed) == 1:
                del props["source"]
            else:
                props["source"]["enum"] = ["auto"] + [x for x in props["source"]["enum"] if x in allowed]
                props["source"]["description"] = ("auto - по порядку из настройки; " +
                                                  "; ".join(f"{x} - {SOURCE_NAMES[x]}" for x in allowed))
        if "online" not in allowed:
            for k in ("bank", "doc_num", "label", "max_chars"):
                props.pop(k, None)
        out.append((name, desc, sch, _bound(fn, scope, allowed), ro))
    return out
