"""Commercial diagnostics: immutable preview, bounded allowlist, no raw logs.

The caller must display the report and obtain explicit consent before network use.
No exception message, path, case details, token or account identifier enters the body.
"""
import hashlib
import hmac
import json
import re
import uuid
from dataclasses import dataclass

COMPONENTS = frozenset(("monitor","kad","general_court","cassation","supreme_court","calendar",
                        "telegram","database","update","login","licensing","mcp","submission",
                        "parser","download","startup","sync","unknown"))
CODES = frozenset(("timeout","network_unavailable","http_error","portal_changed","browser_unavailable",
                   "auth_required","access_denied","parse_error","invalid_document","file_io",
                   "disk_full","db_busy","db_error","update_failed","invalid_signature","lease_expired",
                   "session_replaced","unexpected_error","unknown"))


@dataclass(frozen=True)
class Preview:
    text: str
    session_digest: str
    install_id: str


@dataclass(frozen=True)
class LocalPreview:
    """An explicitly unsubmitted file, never an authenticated report/ticket."""
    text: str


LOCAL_FORMAT = "courtmon-support-local/1"


# Fixed local UI labels. Never derive them from a server body or exception.
SEND_FAILURES = {
    "sign_in": "Для отправки войдите в личный аккаунт и проверьте лицензию.",
    "session_changed": "Сеанс изменился. Для нового сеанса сформируйте новый отчёт.",
    "unavailable": "Отправка отчётов сейчас недоступна на сервере. Повторите позже.",
    "network": "Нет связи с сервером. Проверьте подключение к интернету и повторите отправку.",
    "rate_limit": "Слишком много попыток. Повторите отправку позже.",
    "unconfirmed": "Сервер не подтвердил отчёт. Повторите отправку позже.",
}


class SupportSendError(ValueError):
    def __init__(self, code):
        self.code = code if code in SEND_FAILURES else "unconfirmed"
        super().__init__(SEND_FAILURES[self.code])


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _body(events, version, build, os_family, os_build):
    if (not isinstance(version,str) or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}",version)
            or type(build) is not int or not 0<=build<=9999999
            or os_family not in ("windows","android","ios","other")
            or not isinstance(os_build,str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}",os_build)):
        raise ValueError("Некорректные сведения о версии.")
    if not isinstance(events,list) or not 1<=len(events)<=20:
        raise ValueError("Выберите от одного до двадцати событий.")
    clean=[]
    for event in events:
        if not isinstance(event,dict) or set(event)!={"component","code","count"}:
            raise ValueError("Недопустимый состав события.")
        if (not isinstance(event["component"],str) or event["component"] not in COMPONENTS
                or not isinstance(event["code"],str) or event["code"] not in CODES
                or type(event["count"]) is not int or not 1<=event["count"]<=10000):
            raise ValueError("Недопустимый код события.")
        clean.append(dict(event))
    return {"client_report_id":str(uuid.uuid4()),"app_version":version,"build":build,
            "os":os_family,"os_build":os_build,"events":clean,"consent":True}


def _report_body(events, *, version=None, build=None, os_family=None, os_build=None):
    import platform
    from . import __version__
    if build is None:
        from .updater import current_build
        build=current_build()
    if os_family is None:
        os_family="windows" if platform.system()=="Windows" else "other"
    if os_build is None:
        candidate=platform.version()
        os_build=candidate if re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}",candidate) else "0"
    return _body(events,version if version is not None else __version__,build,os_family,os_build)


def prepare(db,events,*,version=None,build=None,os_family=None,os_build=None):
    """Creates an account-bound report preview only; no network access occurs."""
    from . import license as lic
    if not lic.COMMERCIAL_BUILD:
        raise ValueError("Личная диагностика доступна в коммерческой версии.")
    token=lic._secure_account_token(db)
    if not token:
        raise ValueError("Войдите в личный аккаунт перед отправкой отчёта.")
    body=_report_body(events,version=version,build=build,os_family=os_family,os_build=os_build)
    return Preview(json.dumps(body,ensure_ascii=True,sort_keys=True,indent=2),_digest(token),lic.install_id(db))


def prepare_local(events, *, version=None, build=None, os_family=None, os_build=None):
    """No login, DB, token, install ID or network. Local file only."""
    from . import license as lic
    if not lic.COMMERCIAL_BUILD:
        raise ValueError("Личная диагностика доступна в коммерческой версии.")
    body = _report_body(events, version=version, build=build, os_family=os_family, os_build=os_build)
    body.pop("client_report_id")
    body.pop("consent")
    body.update(format=LOCAL_FORMAT, submitted=False)
    return LocalPreview(json.dumps(body, ensure_ascii=True, sort_keys=True, indent=2))


def local_bytes(preview):
    """Validate without auth; return exact viewed text for explicitly chosen file."""
    if not isinstance(preview, LocalPreview) or not isinstance(preview.text, str) or len(preview.text) > 16384:
        raise ValueError("Локальный отчёт недоступен.")
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError()
            result[key] = value
        return result
    try:
        body = json.loads(preview.text, object_pairs_hook=pairs)
        if (set(body) != {"format", "submitted", "app_version", "build", "os", "os_build", "events"}
                or body["format"] != LOCAL_FORMAT or body["submitted"] is not False):
            raise ValueError()
        _body(body["events"], body["app_version"], body["build"], body["os"], body["os_build"])
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Некорректное содержание локального отчёта.") from None
    return preview.text.encode("utf-8")

def _send(db,preview,consent,mail=False):
    from . import license as lic
    if consent is not True:
        raise ValueError("Необходимо подтвердить просмотр и отправку отчёта.")
    if not isinstance(preview,Preview) or not lic.COMMERCIAL_BUILD:
        raise ValueError("Отчёт недоступен.")
    token=lic._secure_account_token(db)
    if not token:
        raise SupportSendError("sign_in")
    if (not hmac.compare_digest(_digest(token),preview.session_digest)
            or lic.install_id(db)!=preview.install_id):
        raise SupportSendError("session_changed")
    try:
        body=json.loads(preview.text)
        if set(body)!={"client_report_id","app_version","build","os","os_build","events","consent"} or body["consent"] is not True:
            raise ValueError()
        report_id=body["client_report_id"]
        if str(uuid.UUID(report_id))!=report_id or uuid.UUID(report_id).version!=4:
            raise ValueError()
        # Revalidate even though Preview is frozen; never accept arbitrary JSON fields.
        _body(body["events"],body["app_version"],body["build"],body["os"],body["os_build"])
    except (ValueError,TypeError,AttributeError,KeyError):
        raise ValueError("Некорректное содержание отчёта.") from None
    endpoint="/api/account/desktop/support/"+("mail-ticket" if mail else "reports")
    from requests.exceptions import ConnectionError, Timeout
    try:
        status,data=lic._account_post(db,endpoint,{"install_id":preview.install_id,"report":body},token)
    except (ConnectionError, Timeout):
        raise SupportSendError("network") from None
    except Exception:
        raise SupportSendError("unconfirmed") from None
    if type(status) is not int or status != 200:
        code = {401:"sign_in", 403:"unavailable", 404:"unavailable", 405:"unavailable",
                429:"rate_limit"}.get(status, "unconfirmed") if type(status) is int else "unconfirmed"
        raise SupportSendError(code)
    try:
        # Strict JSON comparison also distinguishes true from 1, unlike Python
        # dict equality. A malformed acknowledgment can never report success.
        if (not isinstance(data,dict) or json.dumps(data.get("report"),sort_keys=True,allow_nan=False)
                != json.dumps(body,sort_keys=True,allow_nan=False)):
            raise ValueError()
    except (ValueError,TypeError,RecursionError):
        raise SupportSendError("unconfirmed") from None
    if mail:
        ticket=data.get("ticket")
        if not isinstance(ticket,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",ticket):
            raise SupportSendError("unconfirmed")
        return {"ticket":ticket,"report":body}
    try:
        ack=data["report_id"]
        if str(uuid.UUID(ack))!=ack or uuid.UUID(ack).version!=4:
            raise ValueError()
    except (ValueError,TypeError,AttributeError,KeyError):
        raise SupportSendError("unconfirmed") from None
    return ack


def submit(db,preview,consent=False):
    return _send(db,preview,consent)


def email_envelope(db,preview,consent=False):
    """Returns bounded ticket envelope to save locally; never sends email."""
    return _send(db,preview,consent,mail=True)
