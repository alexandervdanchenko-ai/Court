"""Standalone LOCAL PILOT issuer. Real account/lease logic, synthetic integrations only.

Run explicitly on a fresh isolated directory; never imported by server.run.
No VPS, SMTP, real checkouts, relay, staff or external support. Fixed loopback
TLS and fresh distinct local signing material; never trust the CA globally.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

ORIGIN = "https://127.0.0.1:18443"
HOST = "127.0.0.1"
PORT = 18443
MARKER = "CourtMonitor local synthetic issuer v1\n"
MARKER_NAME = ".courtmonitor-local-pilot"
SHOP = "synthetic-pilot-shop"
KEY = "test_local_pilot_only"
PAYMENT_PREFIX = "pilot-payment-"
MAIL = "test-inbox.txt"
DB = "pilot.sqlite"
SIGNER = "signing-private.pem"
PUBLIC = "signing-public.pem"
CA = "tls-ca.pem"
TLS_CERT = "tls-server.pem"
TLS_KEY = "tls-key.pem"
MANIFEST = "issuer.json"

ACCOUNT_ROUTES = frozenset({
    "/api/account/register", "/api/account/verify", "/api/account/reset",
    "/api/account/reset/complete", "/api/account/desktop/login",
    "/api/account/desktop/lease", "/api/account/desktop/revoke",
    "/api/account/desktop/release", "/api/account/desktop/payment-check",
    "/api/account/desktop/support/reports", "/api/account/desktop/support/mail-ticket",
    "/api/pilot/desktop/checkout",
})
EMAIL_ROUTES = frozenset({
    "/api/account/register", "/api/account/reset", "/api/account/desktop/login",
})
SIMULATION_ROUTES = frozenset({
    "/api/account/desktop/support/reports","/api/account/desktop/support/mail-ticket",
    "/api/account/desktop/payment-check","/api/pilot/desktop/checkout",
})


class PilotError(RuntimeError):
    """Fixed safe message, never raw credential or request body."""


def _reparse(path):
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0) &
                                    getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _root_path(path):
    root = Path(path).absolute()
    if os.name == "nt" and root.drive.startswith("\\\\"):
        raise PilotError("Сетевой каталог запрещён для локального пилота.")
    for part in (root, *root.parents):
        try:
            if _reparse(part):
                raise PilotError("Символическая ссылка или junction запрещены.")
        except FileNotFoundError:
            pass
    return root


_ACL_SCRIPT = r"""
$ErrorActionPreference='Stop'
$p=$env:COURTMON_PILOT_ACL_PATH
$sid=[System.Security.Principal.WindowsIdentity]::GetCurrent().User
if ($env:COURTMON_PILOT_ACL_SET -eq '1') {
    $dir=[System.IO.DirectoryInfo]::new($p)
    # A fresh directory must already be owned by this user. Do not request
    # WRITE_OWNER/SeRestorePrivilege: only replace its DACL.
    $ownerBefore=$dir.GetAccessControl([System.Security.AccessControl.AccessControlSections]::Owner).GetOwner([System.Security.Principal.SecurityIdentifier])
    if ($ownerBefore.Value -ne $sid.Value) { exit 8 }
    $acl=$dir.GetAccessControl([System.Security.AccessControl.AccessControlSections]::Access)
    $acl.SetAccessRuleProtection($true,$false)
    # Python's Windows mode=0700 can install explicit additional ACEs.
    # This is a newly created, owner-verified pilot directory: narrow all
    # existing explicit access to the one owner rule, then verify exact DACL.
    foreach ($existing in @($acl.GetAccessRules($true,$false,[System.Security.Principal.SecurityIdentifier]))) {
        $acl.RemoveAccessRuleSpecific($existing)
    }
    $rule=[System.Security.AccessControl.FileSystemAccessRule]::new(
       $sid,[System.Security.AccessControl.FileSystemRights]::FullControl,
       [System.Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit',
       [System.Security.AccessControl.PropagationFlags]::None,
       [System.Security.AccessControl.AccessControlType]::Allow)
    $acl.AddAccessRule($rule)
    $dir.SetAccessControl($acl)
}
$actual=[System.IO.DirectoryInfo]::new($p).GetAccessControl()
$owner=$actual.GetOwner([System.Security.Principal.SecurityIdentifier])
if ($owner.Value -ne $sid.Value -or -not $actual.AreAccessRulesProtected) { exit 3 }
$rules=$actual.GetAccessRules($true,$true,[System.Security.Principal.SecurityIdentifier])
if ($rules.Count -ne 1) { exit 4 }
$r=$rules[0]
if ($r.IdentityReference.Value -ne $sid.Value -or $r.IsInherited -or
    $r.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow -or
    $r.FileSystemRights -ne [System.Security.AccessControl.FileSystemRights]::FullControl -or
    $r.InheritanceFlags -ne [System.Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit' -or
    $r.PropagationFlags -ne [System.Security.AccessControl.PropagationFlags]::None) { exit 5 }
foreach ($f in ($env:COURTMON_PILOT_ACL_FILES -split "`n")) {
    if (-not $f) { continue }
    $fileAcl=[System.IO.FileInfo]::new($f).GetAccessControl()
    if ($fileAcl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value -ne $sid.Value) { exit 6 }
    $fileRules=$fileAcl.GetAccessRules($true,$true,[System.Security.Principal.SecurityIdentifier])
    if ($fileRules.Count -ne 1 -or $fileRules[0].IdentityReference.Value -ne $sid.Value -or
        $fileRules[0].AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow -or
        $fileRules[0].FileSystemRights -ne [System.Security.AccessControl.FileSystemRights]::FullControl) { exit 7 }
}
"""


def _private_directory(root, *, initialize=False, files=()):
    if not root.is_dir() or _reparse(root):
        raise PilotError("Требуется отдельный локальный каталог.")
    if os.name == "nt":
        # Set and verify protected owner-only inheritable DACL. No shell,
        # localized user names, or untrusted path interpolated into script.
        # .NET access-control APIs avoid PowerShell module autoload failures.
        # Windows filenames cannot contain newline; only actual verified paths.
        env = dict(os.environ, COURTMON_PILOT_ACL_PATH=str(root),
                   COURTMON_PILOT_ACL_SET="1" if initialize else "0",
                   COURTMON_PILOT_ACL_FILES="\n".join(str(p) for p in files))
        try:
            result = subprocess.run(
                ["powershell.exe","-NoProfile","-NonInteractive","-Command",_ACL_SCRIPT],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        except (OSError,subprocess.TimeoutExpired):
            raise PilotError("Не удалось проверить private ACL каталога пилота.") from None
        if result.returncode:
            raise PilotError("Не удалось подтвердить owner-only ACL каталога пилота.")
    else:
        if initialize:
            os.chmod(root,0o700)
        info=root.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise PilotError("Каталог пилота должен принадлежать пользователю и иметь mode 0700.")


def _write_new(path, value):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd,"wb") as stream:
        stream.write(value)
        stream.flush()
        os.fsync(stream.fileno())


def _inside_regular(root, name, optional=False):
    path=root/name
    try:
        if _reparse(path) or not path.is_file():
            raise PilotError("Недопустимый файл в каталоге пилота.")
        if os.name != "nt":
            info=path.stat()
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise PilotError("Файл пилота не изолирован.")
    except FileNotFoundError:
        if not optional:
            raise PilotError("Каталог пилота не инициализирован.") from None
    return path


def initialize(path):
    """Create only a NEW directory; never overwrite any existing key/database."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

    root=_root_path(path)
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        raise PilotError("Выберите новый каталог для локального пилота.") from None
    _private_directory(root, initialize=True)
    signer=ed25519.Ed25519PrivateKey.generate()
    ca_key=ec.generate_private_key(ec.SECP256R1())
    tls_key=ec.generate_private_key(ec.SECP256R1())
    now=datetime.now(timezone.utc)
    ca_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"CourtMonitor LOCAL PILOT CA")])
    tls_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,HOST)])
    ca=(x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True)
        .add_extension(x509.KeyUsage(digital_signature=False,content_commitment=False,key_encipherment=False,
                      data_encipherment=False,key_agreement=False,key_cert_sign=True,crl_sign=True,
                      encipher_only=False,decipher_only=False),critical=True)
        .sign(ca_key,hashes.SHA256()))
    cert=(x509.CertificateBuilder().subject_name(tls_name).issuer_name(ca_name)
          .public_key(tls_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=30))
          .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
          .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(HOST))]),critical=False)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
          .sign(ca_key,hashes.SHA256()))
    pem=serialization.Encoding.PEM
    def private_bytes(key):
        return key.private_bytes(pem,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    _write_new(root/SIGNER,private_bytes(signer))
    _write_new(root/PUBLIC,signer.public_key().public_bytes(pem,serialization.PublicFormat.SubjectPublicKeyInfo))
    _write_new(root/CA,ca.public_bytes(pem))
    _write_new(root/TLS_CERT,cert.public_bytes(pem))
    _write_new(root/TLS_KEY,private_bytes(tls_key))
    # CA private key never persisted.
    manifest={"mode":"local-pilot-v1","origin":ORIGIN,"signing_public":PUBLIC,
              "ca_cert":CA,"inbox":MAIL,"simulation":True}
    _write_new(root/MANIFEST,json.dumps(manifest,ensure_ascii=False,indent=2).encode("utf-8"))
    _write_new(root/MAIL,"ТЕСТОВАЯ ПОЧТА — никуда не отправляется. Пока нет писем.\n".encode("utf-8"))
    # Write marker LAST; incomplete initialization can never be served.
    _write_new(root/MARKER_NAME,MARKER.encode("utf-8"))
    return root


def _verify_root(path):
    root=_root_path(path)
    files=[_inside_regular(root,name) for name in (SIGNER,PUBLIC,CA,TLS_CERT,TLS_KEY,MANIFEST,MAIL,MARKER_NAME)]
    for name in (DB,DB+"-wal",DB+"-shm",DB+"-journal"):
        p=_inside_regular(root,name,optional=True)
        if p.exists():
            files.append(p)
    _private_directory(root,files=files)
    marker=root/MARKER_NAME
    if marker.stat().st_size != len(MARKER.encode("utf-8")) or marker.read_text(encoding="utf-8") != MARKER:
        raise PilotError("Неверная метка локального пилота.")
    return root


def _capture(root, email, purpose, token):
    # Only the test inbox file under the already verified private pilot root
    # receives the one-time token. Never expose it via HTTP or log it.
    if not email.endswith(".invalid") or purpose not in ("register","reset") or not re.fullmatch(r"[A-Za-z0-9_-]{43}",token):
        raise PilotError("Недопустимое тестовое письмо.")
    inbox=_inside_regular(root,MAIL)
    _private_directory(root,files=(inbox,))
    body=("ТЕСТОВОЕ ПИСЬМО — никуда не отправлено.\n"
          f"Тестовый адрес: {email}\nДействие: {'регистрация' if purpose=='register' else 'восстановление пароля'}\n"
          "Срок действия кода: 30 минут. Используйте последнее письмо.\n"
          "Скопируйте код в окно программы:\n"+token+"\n")
    temporary=root/(".mail-"+uuid.uuid4().hex)
    try:
        _write_new(temporary,body.encode("utf-8"))
        os.replace(temporary,root/MAIL)
    finally:
        if temporary.exists():
            temporary.unlink()


def _configure_isolated_process(root):
    # Standalone subprocess only; scrub inherited integration settings without
    # reading or logging any values from the operator's environment.
    for name in tuple(os.environ):
        if (name.startswith(("YOOKASSA_","ACCOUNT_SMTP_","PERSONAL_MOBILE_","STAFF_"))
                or name in ("WEBHOOK_SECRET","PUBLIC_BASE_URL","LICENSE_PRIVATE_KEY","COURTMON_LICENSE_MODE")):
            os.environ.pop(name,None)
    # Force explicit private key checks and keep production checkout gate
    # CLOSED. Only the standalone pilot route below creates synthetic orders.
    if os.name!="nt":
        os.umask(0o077)
    os.environ.update(COURTMON_LICENSE_MODE="production",LICENSE_PRIVATE_KEY=str(root/SIGNER),
                      YOOKASSA_SHOP_ID=SHOP,YOOKASSA_SECRET_KEY=KEY,
                      PUBLIC_BASE_URL=ORIGIN)


def _provider_payment(order, status):
    return {"id":PAYMENT_PREFIX+order["order_id"],"test":True,
            "paid":status=="succeeded","status":status,
            "recipient":{"account_id":SHOP},
            "metadata":{"firm_id":str(order["firm_id"]),"order_id":order["order_id"]},
            "amount":{"value":order["amount"],"currency":order["currency"]},
            "payment_method":{"type":"sbp"}}


def create_pilot_app(path):
    """Use production account/lease logic; isolated process and database only."""
    from flask import jsonify, request
    root=_verify_root(path)
    _configure_isolated_process(root)
    from admincenter import create_app
    from admincenter.accounts import AuthError, normalize_email, PRICE_RUB, PERIOD_DAYS
    from admincenter.storage import CheckoutPending, CheckoutRateLimit
    from admincenter.web_auth import bearer_token

    def deny_provider(*args,**kwargs):
        raise PilotError("Реальные платёжные операции запрещены в локальном пилоте.")

    app=create_app(root/DB,webhook_secret="",yookassa_create=deny_provider,
                   yookassa_fetch=deny_provider,public_base_url=ORIGIN,
                   account_mailer=lambda email,purpose,token:_capture(root,email,purpose,token))
    service=app.config["ACCOUNTS"]
    store=app.config["STORE"]
    app.logger.disabled=True
    app.config["MAX_CONTENT_LENGTH"]=16*1024

    def fake_fetch(payment_id,shop,secret):
        # The only simulated provider observation comes from the exact stored
        # order in the pilot database, never from a client-supplied amount.
        if (shop!=SHOP or secret!=KEY or not isinstance(payment_id,str)
                or not payment_id.startswith(PAYMENT_PREFIX)):
            raise PilotError("Локальная сверка чужого платежа запрещена.")
        order=store.payment_order(payment_id[len(PAYMENT_PREFIX):])
        if (not order or order["shop_id"]!=SHOP or order["provider"]!="yookassa"
                or order["provider_payment_id"]!=payment_id or order["mode"]!="manual"
                or order["currency"]!="RUB" or order["provider_status"]=="canceled"):
            raise PilotError("Не найден локальный тестовый платёж.")
        return _provider_payment(order,"succeeded")

    app.config["YOOKASSA_FETCH"]=fake_fetch

    def fail(message,status):
        return jsonify({"error":message,"simulation":True}),status

    def gate():
        # First guard; no staff/admin/webhook/relay/static/real checkout route
        # can ever execute. No reverse proxy, forwarded origin, or DNS host.
        if (request.remote_addr!=HOST or request.scheme!="https"
                or request.host!=f"{HOST}:{PORT}" or request.query_string
                or any(name.lower()=="forwarded" or name.lower().startswith("x-forwarded-") for name in request.headers.keys())
                or request.headers.get("Origin","") not in ("",ORIGIN)):
            return fail("Недопустимый локальный запрос.",403)
        if request.method=="GET" and request.path=="/api/health":
            return jsonify({"ok":True,"simulation":True})
        if request.method!="POST" or request.path not in ACCOUNT_ROUTES:
            return fail("Функция отключена в локальном пилоте.",403)
        if not request.is_json:
            return fail("Требуется JSON.",400)
        if request.path in EMAIL_ROUTES:
            request.max_content_length=8192
            data=request.get_json(silent=True)
            keys={"email","password","install_id"} if request.path.endswith("/login") else {"email"}
            if not isinstance(data,dict) or set(data)!=keys:
                return fail("Некорректный тестовый запрос.",400)
            try:
                email=normalize_email(data.get("email") if isinstance(data,dict) else None)
            except AuthError:
                return fail("Укажите тестовую почту в домене .invalid.",400)
            if not email.endswith(".invalid"):
                return fail("Разрешена только тестовая почта в домене .invalid.",400)
        return None

    app.before_request_funcs.setdefault(None,[]).insert(0,gate)

    @app.after_request
    def simulation(response):
        response.headers["X-CourtMonitor-Local-Pilot"]="1"
        response.headers["Cache-Control"]="no-store"
        if request.path in SIMULATION_ROUTES and response.is_json:
            value=response.get_json(silent=True)
            if isinstance(value,dict):
                value["simulation"]=True
                response.set_data(app.json.dumps(value))
        return response

    @app.errorhandler(Exception)
    def safe_error(exc):
        code=getattr(exc,"code",500)
        return fail("Локальный тестовый запрос не выполнен.",code if isinstance(code,int) and 400<=code<=599 else 500)

    @app.post("/api/pilot/desktop/checkout")
    def pilot_checkout():
        request.max_content_length=4096
        data=request.get_json(silent=True)
        if not isinstance(data,dict) or set(data)!={"install_id","order_id","confirm"} or data["confirm"] is not True:
            return fail("Требуется явное подтверждение тестовой оплаты.",400)
        try:
            oid=str(uuid.UUID(data["order_id"]))
            if oid!=data["order_id"] or uuid.UUID(oid).version!=4:
                raise ValueError()
        except (ValueError,TypeError,AttributeError):
            return fail("Некорректный тестовый заказ.",400)
        try:
            owner=service.desktop_payment_owner(bearer_token(),data["install_id"])
        except AuthError:
            return fail("Требуется вход.",403)
        if owner is None:
            return fail("Сеанс завершён.",403)
        if not service._reserve("pilot-checkout:"+str(owner["account_id"]),12):
            return fail("Слишком много попыток. Повторите позже.",429)
        try:
            order=store.payment_order(oid)
            if order is not None:
                if (order["firm_id"]!=owner["firm_id"] or order["shop_id"]!=SHOP
                        or order["mode"]!="manual" or bool(order["save_method"])):
                    return fail("Заказ недоступен.",409)
                if order["credited_until"]:
                    return jsonify({"ok":True,"simulation":True,"state":"credited",
                                    "message":"ТЕСТОВАЯ ОПЛАТА уже учтена. Деньги не списываются."})
                if order["provider_payment_id"] not in (None,PAYMENT_PREFIX+oid) or order["provider_status"]=="canceled":
                    return fail("Заказ требует локальной сверки.",409)
            else:
                order=store.create_payment_order(oid,owner["firm_id"],SHOP,PRICE_RUB,PERIOD_DAYS,
                            personal_limit=True,browser_single_pending=True)
            # Real immutable local order and pending binding. Only ordinary
            # desktop payment-check can reconcile fake_fetch and credit it.
            store.observe_order_payment(oid,SHOP,_provider_payment(order,"pending"))
        except (CheckoutPending,CheckoutRateLimit):
            return fail("Завершите прежний тестовый заказ или повторите позже.",409)
        except (ValueError,TypeError):
            return fail("Не удалось создать тестовый заказ.",409)
        return jsonify({"ok":True,"simulation":True,"state":"pending",
                        "message":"ТЕСТОВАЯ ОПЛАТА — деньги не списываются. Нажмите «Проверить оплату и лицензию»."})
    return app


def _deny_outbound():
    """Only for this standalone server process; it never needs outgoing sockets."""
    original_connect=socket.socket.connect
    original_connect_ex=socket.socket.connect_ex
    def connect(sock,address):
        if sock.family in (socket.AF_INET,socket.AF_INET6):
            raise OSError("Outbound network disabled in local issuer")
        return original_connect(sock,address)
    def connect_ex(sock,address):
        if sock.family in (socket.AF_INET,socket.AF_INET6):
            raise OSError("Outbound network disabled in local issuer")
        return original_connect_ex(sock,address)
    socket.socket.connect=connect
    socket.socket.connect_ex=connect_ex


def serve(path):
    from werkzeug.serving import make_server, WSGIRequestHandler
    root=_verify_root(path)
    app=create_pilot_app(root)
    _deny_outbound()
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(root/TLS_CERT,root/TLS_KEY)
    class Quiet(WSGIRequestHandler):
        def log(self,*args,**kwargs):
            pass  # No request paths, values, malformed headers or tokens logged.
    server=make_server(HOST,PORT,app,ssl_context=context,threaded=False,request_handler=Quiet)
    print("ТЕСТОВЫЙ локальный сервер готов: "+ORIGIN,flush=True)
    print("Почта/оплата/поддержка — симуляция. Откройте test-inbox.txt в каталоге пилота.",flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser=argparse.ArgumentParser(description="CourtMonitor LOCAL PILOT; no VPS or real integrations")
    parser.add_argument("action",choices=("init","serve"))
    parser.add_argument("--root",required=True,type=Path)
    args=parser.parse_args()
    try:
        if args.action=="init":
            root=initialize(args.root)
            print("Локальный пилот инициализирован; публичное описание: "+str(root/MANIFEST))
        else:
            serve(args.root)
        return 0
    except Exception:
        # Never log exception strings that could include file contents/credentials.
        print("Не удалось подготовить или запустить локальный пилот. Проверьте отдельный каталог, ACL и порт 18443.",file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
