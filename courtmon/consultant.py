"""Поиск в СПС КонсультантПлюс через API (протокол gRPC).

API КонсультантПлюс (consapi01.consultant.ru:443) принимает запросы по gRPC с авторизацией Basic (логин и пароль,
выданные КонсультантПлюс). Рефлексия на сервере отключена, поэтому описание методов берётся из файлов .proto,
которые КонсультантПлюс передаёт клиенту вместе с логином: consult_ext_service.proto и common.proto. Файлы кладутся
в папку «КонсультантПлюс» рабочей папки программы (Настройки → «КонсультантПлюс» → «Выбрать файлы .proto…»).
Программа сама собирает из них описание (protoset) — protoc и grpcurl устанавливать не нужно — и вызывает методы
без заранее сгенерированного кода: запросы и ответы — словари в том же виде, что показывает grpcurl.

Основной метод — быстрый поиск ConsultPb.ConsExt/QuickSearchExt (потоковый ответ): документы с названием
и действующей редакцией, банком и номером документа, номером параграфа и фрагментами текста с подсветкой.
Остальные методы из .proto доступны через call() (и инструмент Claude consultant_call) — их перечень даёт methods().
"""
import base64
import hashlib
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from . import pilot_integrations as PI

DEFAULT_HOST = "consapi01.consultant.ru:443"
SEARCH_METHOD = "ConsultPb.ConsExt/QuickSearchExt"
PROTO_FILES = ("consult_ext_service.proto", "common.proto")
TIMEOUT = 60
LINK = "https://login.consultant.ru/link/?req=doc&base={bank}&n={num}"


class ConsultantError(Exception):
    """Понятное пользователю сообщение об ошибке обращения к КонсультантПлюс."""


# ---------------------------------------------------------------- настройки
@dataclass
class Settings:
    login: str = ""
    password: str = ""
    host: str = DEFAULT_HOST
    proto_dir: Path = None

    @property
    def configured(self):
        return bool(self.login and self.password)


def default_proto_dir() -> Path:
    from .paths import app_dir
    return app_dir() / "КонсультантПлюс"


def settings(db) -> Settings:
    if PI.active():
        return Settings(host="", proto_dir=None)
    d = (db.get_setting("cons_proto_dir", "") or "").strip()
    return Settings(login=(db.get_setting("cons_login", "") or "").strip(),
                    password=db.get_setting("cons_password", "") or "",
                    host=(db.get_setting("cons_host", "") or "").strip() or DEFAULT_HOST,
                    proto_dir=Path(d) if d else default_proto_dir())


def install_protos(files, dest: Path = None) -> list:
    """Копирует выбранные пользователем файлы .proto в папку программы (исходники в «Загрузках» могут быть удалены).
    Возвращает список скопированных имён."""
    PI.require_real(ConsultantError)
    dest = Path(dest or default_proto_dir())
    dest.mkdir(parents=True, exist_ok=True)
    done = []
    for f in files:
        p = Path(f)
        if p.suffix.lower() != ".proto":
            continue
        shutil.copyfile(p, dest / p.name)
        done.append(p.name)
    if done:
        _CACHE.clear()
    return done


def proto_state(proto_dir: Path) -> str:
    """Короткое описание состояния папки с .proto для окна настроек."""
    if PI.active():
        return PI.NOTICE
    proto_dir = Path(proto_dir)
    have = sorted(p.name for p in proto_dir.glob("*.proto")) if proto_dir.is_dir() else []
    missing = [n for n in PROTO_FILES if n not in have]
    if not have:
        return f"файлы .proto не найдены (нужны {', '.join(PROTO_FILES)})"
    if missing:
        return f"есть {', '.join(have)}; не хватает {', '.join(missing)}"
    return "файлы на месте: " + ", ".join(have)


# ---------------------------------------------------------------- описание методов (.proto → protoset → классы)
_CACHE = {}


def _well_known_include():
    """Папка стандартных .proto (google/protobuf/descriptor.proto и др.) из пакета grpc_tools."""
    import grpc_tools
    return str(Path(grpc_tools.__file__).parent / "_proto")


def build_protoset(proto_dir: Path) -> bytes:
    """Собирает FileDescriptorSet (то же, что protoc --include_imports --descriptor_set_out) из всех .proto папки.
    Результат кешируется в файле consultpb.protoset рядом с .proto и пересобирается при изменении файлов."""
    proto_dir = Path(proto_dir)
    files = sorted(proto_dir.glob("*.proto")) if proto_dir.is_dir() else []
    if not files:
        raise ConsultantError(
            f"Не найдены файлы описания API КонсультантПлюс ({', '.join(PROTO_FILES)}) в папке {proto_dir}. "
            "Их присылает КонсультантПлюс вместе с логином и паролем; укажите их в настройках программы: "
            "Настройки → «КонсультантПлюс» → «Выбрать файлы .proto…».")
    sig = hashlib.sha256()
    for f in files:
        sig.update(f.name.encode()); sig.update(f.read_bytes())
    digest = sig.hexdigest()
    out = proto_dir / "consultpb.protoset"
    stamp = proto_dir / "consultpb.protoset.sha256"
    try:
        if out.is_file() and stamp.is_file() and stamp.read_text(encoding="ascii", errors="replace").strip() == digest:
            return out.read_bytes()
    except (OSError, ValueError):   # ValueError: испорченная отметка не в кодировке системы (UnicodeDecodeError)
        pass
    from grpc_tools import protoc
    args = ["protoc", f"-I{proto_dir}", f"-I{_well_known_include()}", "--include_imports",
            f"--descriptor_set_out={out}"] + [f.name for f in files]
    import contextlib
    import io
    import os
    err = io.StringIO()
    cwd = os.getcwd()
    try:
        os.chdir(proto_dir)                     # как в инструкции КонсультантПлюс: protoc запускается из папки .proto
        with contextlib.redirect_stderr(err):
            code = protoc.main(args)
    finally:
        os.chdir(cwd)
    if code != 0 or not out.is_file():
        raise ConsultantError(f"Не удалось разобрать файлы .proto ({', '.join(f.name for f in files)}): "
                              f"{err.getvalue().strip() or f'код {code}'}")
    try:
        stamp.write_text(digest, encoding="ascii")
    except OSError:
        pass
    return out.read_bytes()


class Schema:
    """Описание сервисов API: пул дескрипторов, методы и классы сообщений."""

    def __init__(self, protoset: bytes):
        from google.protobuf import descriptor_pb2, descriptor_pool
        fds = descriptor_pb2.FileDescriptorSet.FromString(protoset)
        self.pool = descriptor_pool.DescriptorPool()
        for fd in fds.file:                      # --include_imports: зависимости идут раньше зависящих файлов
            self.pool.Add(fd)
        self.methods = {}                         # «Пакет.Сервис/Метод» → сведения о методе
        for fd in fds.file:
            pkg = fd.package
            for svc in fd.service:
                full = f"{pkg}.{svc.name}" if pkg else svc.name
                for m in svc.method:
                    self.methods[f"{full}/{m.name}"] = {
                        "input": m.input_type.lstrip("."), "output": m.output_type.lstrip("."),
                        "server_streaming": m.server_streaming, "client_streaming": m.client_streaming}

    def message_class(self, full_name):
        from google.protobuf import message_factory
        return message_factory.GetMessageClass(self.pool.FindMessageTypeByName(full_name))

    def resolve(self, method: str) -> str:
        """Полное имя метода по полному или краткому («QuickSearchExt», «ConsExt.QuickSearchExt»)."""
        m = (method or "").strip().lstrip("/").replace(" ", "")
        if m in self.methods:
            return m
        if "/" not in m and m.count(".") >= 2:            # формат grpcurl describe: ConsultPb.ConsExt.QuickSearchExt
            alt = m[::-1].replace(".", "/", 1)[::-1]
            if alt in self.methods:
                return alt
        hits = [k for k in self.methods if k.split("/")[-1].lower() == m.split("/")[-1].split(".")[-1].lower()]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise ConsultantError(f"метод «{method}» не найден в описании API; доступны: {', '.join(sorted(self.methods))}")
        raise ConsultantError(f"метод «{method}» неоднозначен: {', '.join(hits)}")

    def describe(self, full_name, depth=0):
        """Поля сообщения (имя, тип, повторяемость) — для подсказки, как составить запрос."""
        d = self.pool.FindMessageTypeByName(full_name)
        out = []
        for f in d.fields:
            item = {"name": f.name, "json": f.json_name, "type": _type_name(f)}
            if _is_repeated(f):
                item["repeated"] = True
            if f.message_type is not None and depth < 2 and not f.message_type.GetOptions().map_entry:
                item["fields"] = self.describe(f.message_type.full_name, depth + 1)
            out.append(item)
        return out


def _is_repeated(f):
    try:
        return f.is_repeated
    except AttributeError:          # прежние версии protobuf
        return f.label == f.LABEL_REPEATED


_TYPE_NAMES = {1: "double", 2: "float", 3: "int64", 4: "uint64", 5: "int32", 6: "fixed64", 7: "fixed32", 8: "bool",
               9: "string", 12: "bytes", 13: "uint32", 15: "sfixed32", 16: "sfixed64", 17: "sint32", 18: "sint64"}


def _type_name(f):
    if f.message_type is not None:
        return f.message_type.full_name
    if f.enum_type is not None:
        return "enum " + f.enum_type.full_name + " (" + ", ".join(v.name for v in f.enum_type.values) + ")"
    return _TYPE_NAMES.get(f.type, str(f.type))


def schema(proto_dir: Path) -> Schema:
    data = build_protoset(proto_dir)
    key = hashlib.sha256(data).hexdigest()
    s = _CACHE.get(key)
    if s is None:
        _CACHE.clear()
        s = _CACHE[key] = Schema(data)
    return s


# ---------------------------------------------------------------- вызов методов
def _channel(host: str):
    PI.require_real(ConsultantError)
    import grpc
    host = (host or DEFAULT_HOST).strip()
    for pre in ("https://", "grpcs://"):
        if host.lower().startswith(pre):
            host = host[len(pre):]
    host = host.rstrip("/")
    if host.lower().startswith(("http://", "grpc://")):          # без шифрования — только для проверок программы
        return grpc.insecure_channel(host.split("://", 1)[1])
    if ":" not in host:
        host += ":443"
    return grpc.secure_channel(host, grpc.ssl_channel_credentials())


def _auth(cfg: Settings):
    token = base64.b64encode(f"{cfg.login}:{cfg.password}".encode("utf-8")).decode("ascii")
    return [("authorization", f"Basic {token}")]


def _grpc_error(ex) -> ConsultantError:
    import grpc
    code = ex.code() if hasattr(ex, "code") else None
    detail = (ex.details() if hasattr(ex, "details") else "") or ""
    text = {
        grpc.StatusCode.UNAUTHENTICATED: "КонсультантПлюс не принял логин или пароль API (проверьте их в настройках).",
        grpc.StatusCode.PERMISSION_DENIED: "У учётной записи нет доступа к этому методу API КонсультантПлюс "
                                           "(нужна роль Grpc_ConsExt — обратитесь в КонсультантПлюс).",
        grpc.StatusCode.UNAVAILABLE: "Сервер API КонсультантПлюс недоступен (нет подключения к интернету, сервер "
                                     "занят или адрес указан неверно).",
        grpc.StatusCode.DEADLINE_EXCEEDED: "КонсультантПлюс не ответил вовремя — повторите запрос.",
        grpc.StatusCode.RESOURCE_EXHAUSTED: "Исчерпан лимит запросов к API КонсультантПлюс.",
        grpc.StatusCode.UNIMPLEMENTED: "Сервер не поддерживает этот метод — возможно, файлы .proto устарели "
                                       "(запросите актуальные в КонсультантПлюс).",
        grpc.StatusCode.INVALID_ARGUMENT: "КонсультантПлюс отклонил запрос как неверный.",
    }.get(code, f"Ошибка API КонсультантПлюс ({getattr(code, 'name', code)}).")
    return ConsultantError(f"{text} {detail}".strip())


def call(cfg: Settings, method: str, request: dict = None, limit: int = 50, timeout: int = TIMEOUT) -> list:
    """Вызов метода API. request — словарь полей запроса (имена как в .proto или как в JSON grpcurl).
    Возвращает список ответов (словари в виде JSON grpcurl); у потоковых методов — не больше limit сообщений."""
    PI.require_real(ConsultantError)
    if not cfg.configured:
        raise ConsultantError("Не указаны логин и пароль API КонсультантПлюс (Настройки → «КонсультантПлюс»).")
    import grpc
    from google.protobuf import json_format
    sch = schema(cfg.proto_dir)
    name = sch.resolve(method)
    info = sch.methods[name]
    if info["client_streaming"]:
        raise ConsultantError(f"метод {name} принимает поток запросов — такой вызов программой не поддерживается")
    req_cls, resp_cls = sch.message_class(info["input"]), sch.message_class(info["output"])
    try:
        req = json_format.ParseDict(request or {}, req_cls(), ignore_unknown_fields=False)
    except json_format.ParseError as ex:
        raise ConsultantError(f"неверные поля запроса к {name}: {ex}. "
                              f"Поля запроса: {', '.join(f['name'] for f in sch.describe(info['input']))}")
    path = "/" + name
    ch = _channel(cfg.host)
    out = []
    try:
        if info["server_streaming"]:
            stub = ch.unary_stream(path, request_serializer=req_cls.SerializeToString,
                                   response_deserializer=resp_cls.FromString)
            stream = stub(req, metadata=_auth(cfg), timeout=timeout)
            try:
                for msg in stream:
                    out.append(_to_dict(msg))
                    if limit and len(out) >= limit:
                        break
            finally:
                stream.cancel()
        else:
            stub = ch.unary_unary(path, request_serializer=req_cls.SerializeToString,
                                  response_deserializer=resp_cls.FromString)
            out.append(_to_dict(stub(req, metadata=_auth(cfg), timeout=timeout)))
    except grpc.RpcError as ex:
        if ex.code() == grpc.StatusCode.CANCELLED and out:     # поток прерван нами после нужного числа сообщений
            return out
        raise _grpc_error(ex) from None
    finally:
        ch.close()
    return out


def _to_dict(msg):
    from google.protobuf import json_format
    return json_format.MessageToDict(msg)


def methods(cfg: Settings, with_fields=True) -> list:
    """Перечень методов API из файлов .proto (для выбора метода и составления запроса)."""
    PI.require_real(ConsultantError)
    sch = schema(cfg.proto_dir)
    out = []
    for name, info in sorted(sch.methods.items()):
        item = {"method": name, "request": info["input"], "response": info["output"],
                "stream": info["server_streaming"]}
        if with_fields:
            item["request_fields"] = sch.describe(info["input"])
        out.append(item)
    return out


# ---------------------------------------------------------------- быстрый поиск
@dataclass
class Quote:
    par: int = None
    text: str = ""
    marks: list = field(default_factory=list)      # [(начало, конец)] — найденные слова


@dataclass
class Doc:
    title: str = ""
    bank: str = ""
    num: int = None
    par: int = None
    label: int = None
    quotes: list = field(default_factory=list)
    contents: str = ""
    raw: dict = field(default_factory=dict)
    # сведения локальной версии (КонсультантПлюс на флешке)
    origin: str = "api"                       # api — через API, local — КонсультантПлюс на флешке
    kind: str = ""                            # «Готовое решение», «Вопрос», «Путеводитель…»
    status: str = ""                          # «Документ утратил силу или отменен» и т.п.
    annotation: dict = field(default_factory=dict)   # аннотация практики: категория спора, требования, решение
    uid: str = ""
    index: int = None                         # номер в списке результатов (для открытия документа)

    @property
    def link(self):
        if not (self.bank and self.num):
            return ""
        url = LINK.format(bank=self.bank, num=self.num)
        return url + (f"&dst={self.label}" if self.label else "")

    @property
    def name(self):
        """Название без строк о редакции (первая строка заголовка)."""
        return (self.title or "").split("\n")[0].strip() or f"{self.bank} № {self.num}"

    @property
    def edition(self):
        return " ".join(x.strip() for x in (self.title or "").split("\n")[1:] if x.strip())

    def as_dict(self, quotes=True):
        d = {"index": self.index, "kind": self.kind, "title": self.title, "status": self.status,
             "bank": self.bank, "doc_num": self.num, "par_num": self.par, "label": self.label,
             "link": self.link, "annotation": self.annotation or None, "uid": self.uid, "origin": self.origin}
        if quotes and self.quotes:
            d["quotes"] = [{"par": q.par, "text": q.text} for q in self.quotes]
        if self.contents:
            d["contents_item"] = self.contents
        return {k: v for k, v in d.items() if v not in (None, "", [])}


def _paragraphs(block):
    out = []
    for p in (block or {}).get("paragraphs") or []:
        marks = [(int(s.get("beginPos", 0)), int(s.get("endPos", 0))) for s in p.get("spans") or []
                 if not s.get("style")]          # style DOCNAME_HIGHLIGHTED — оформление названия, не найденные слова
        out.append((p.get("text") or "", marks))
    return out


def _contents(d):
    c = d.get("contentsItem")
    if not c:
        return ""
    if isinstance(c, str):
        return c
    for key in ("title", "text", "name"):
        if isinstance(c.get(key), str):
            return c[key]
    return " ".join(str(v) for v in c.values() if isinstance(v, (str, int)))


def parse_doc(d: dict) -> Doc:
    lab = d.get("docParLabel") or {}
    doc = Doc(title=d.get("title") or "", bank=lab.get("bankName") or "",
              num=_int(lab.get("docNum")), par=_int(lab.get("parNum")), label=_int(lab.get("label")),
              contents=_contents(d), raw=d)
    hi = d.get("highlightInfo") or {}
    if not doc.title:
        doc.title = "\n".join(t for t, _m in _paragraphs(hi.get("title")))
    for q in hi.get("quotes") or []:
        for text, marks in _paragraphs(q.get("highlight")):
            doc.quotes.append(Quote(par=_int(q.get("startPar")), text=text, marks=marks))
    return doc


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def search(cfg: Settings, query: str, limit: int = 10, quotes: bool = True, contents: bool = False,
           timeout: int = TIMEOUT) -> list:
    """Быстрый поиск (QuickSearchExt). Возвращает не больше limit документов (Doc)."""
    query = (query or "").strip()
    if not query:
        raise ConsultantError("Пустой запрос.")
    limit = max(1, min(int(limit or 10), 100))
    req = {"query": query, "get_title": True, "get_highlight_info": bool(quotes),
           "get_contents_item": bool(contents), "chunk_size": min(limit, 50)}
    docs, seen = [], set()
    # ответ — поток сообщений, в каждом несколько документов; сообщений не больше, чем нужно документов
    for msg in call(cfg, SEARCH_METHOD, req, limit=limit, timeout=timeout):
        for d in msg.get("documents") or []:
            doc = parse_doc(d)
            key = (doc.bank, doc.num, doc.par)
            if key in seen:
                continue
            seen.add(key)
            docs.append(doc)
            if len(docs) >= limit:
                return docs
    return docs


def check(cfg: Settings) -> str:
    """Проверка подключения: описание API, логин и пароль, ответ сервера."""
    PI.require_real(ConsultantError)
    sch = schema(cfg.proto_dir)
    if SEARCH_METHOD not in sch.methods:
        return (f"Файлы .proto прочитаны ({len(sch.methods)} методов), но метода быстрого поиска {SEARCH_METHOD} "
                "в них нет — поиск недоступен, остальные методы можно вызывать через Claude.")
    docs = search(cfg, "трудовой договор", limit=1, quotes=False)
    if not docs:
        return "Подключение работает, но на проверочный запрос документы не найдены."
    return f"Подключение работает. Методов в описании API: {len(sch.methods)}. Проверочный запрос нашёл: {docs[0].name}"


def citation(doc: Doc) -> str:
    """Строка для ссылки в документе: название, редакция и источник."""
    s = doc.name
    if doc.edition:
        s += f" {doc.edition}"
    return s + " // СПС КонсультантПлюс"


# ---------------------------------------------------------------- выбор источника: API или КонсультантПлюс на флешке
MODES = {"auto": "Автоматически: по очереди КонсультантПлюс на флешке, онлайн через ego, API",
         "api": "Только API КонсультантПлюс (нужен интернет)",
         "local": "Только КонсультантПлюс на флешке (без интернета)",
         "online": "Только КонсультантПлюс онлайн через браузер ego (нужен вход в ego)"}


def mode(db) -> str:
    m = (db.get_setting("cons_mode", "") if db is not None else "") or "auto"
    return m if m in MODES else "auto"


def from_local(it: dict) -> Doc:
    title = it.get("title", "") + (("\n" + it["source"]) if it.get("source") else "")
    return Doc(title=title, origin="local", kind=it.get("kind", ""), status=it.get("status", ""),
               annotation=dict(it.get("annotation") or {}), uid=it.get("uid", ""), index=it.get("index"),
               quotes=[Quote(text=it["snippet"])] if it.get("snippet") else [])


def search_any(db, query, section="all", limit=10, source=None):
    """Поиск в КонсультантПлюс по очереди источников (consultant_tools.order: флешка, онлайн через ego, API или один
    указанный). Возвращает (документы, источник: local|online|api). section: all, law, admin, court, consult, forms
    (в API разделы не выбираются)."""
    PI.require_real(ConsultantError)
    from .consultant_tools import SOURCE_NAMES, order
    try:
        cfg = settings(db)
    except AttributeError:                      # без базы (проверки) — API не настроен
        cfg = Settings()
    srcs = order(db, source if source in SOURCE_NAMES else None)
    errors = []
    for src in srcs:
        try:
            if src == "api":
                usable = cfg.configured and any(Path(cfg.proto_dir).glob("*.proto")) if cfg.proto_dir else False
                if not usable and len(srcs) > 1:
                    continue
                return search(cfg, query, limit=limit), "api"
            if src == "online":
                from . import kplus_online as KO
                return KO.Online().search(query, section, limit)[0], "online"
            from . import kplus_local as KL
            items = KL.KPlus(db).search(query, section, limit)
            return [from_local(it) for it in items], "local"
        except ConsultantError as ex:
            if len(srcs) == 1:
                raise
            errors.append(f"{SOURCE_NAMES[src]}: {ex}")
        except Exception as ex:  # noqa — нет связи с ego и т.п.: следующий источник
            if len(srcs) == 1:
                raise ConsultantError(f"{SOURCE_NAMES[src]}: {ex}")
            errors.append(f"{SOURCE_NAMES[src]}: {ex}")
    raise ConsultantError(" ".join(errors) or "Не подключены ни КонсультантПлюс на флешке, ни онлайн-версия, ни API "
                                              "(Настройки → «КонсультантПлюс»).")
