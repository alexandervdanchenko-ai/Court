"""REVIEW ONLY: one-shot synthetic CourtMonitor staff fixture bootstrap.
Never install or start a service. Run only after authorized review of the
exact runtime inventory, as root with isolated venv (-I -B). No live accounts.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time
from datetime import datetime, timedelta, timezone

STATE = Path("/var/lib/courtstaff")
CONFIG = Path("/etc/courtstaff")
SOURCE = Path("/opt/courtstaff/server")
STATE_NAMES = ("synthetic-staff.sqlite",)
CONFIG_NAMES = ("synthetic-signing.pem", "tls-cert.pem", "tls-private.pem", "staff-pilot.env")
HOST = "courtmon-staff.localhost"
ORIGIN = "https://" + HOST
STAGE = "private-staff-synthetic-readonly"
CONFIRM = "--confirm-synthetic-bootstrap"
EXPECTED_UID=997
EXPECTED_GID=988
BOOTSTRAP_CHILD_DEADLINE_SECONDS=180
# Exact 70931de runtime server file SHA-256, source package verified separately.
SOURCE_SHA256 = {
    "admincenter/__init__.py": "665276b51e9e57449db266832cc50182e1a1d044c29dc68fca7e70c1e8dba562",
    "admincenter/account_pages.py": "e8f385b26df9a173a2fedd7a17b5a65d0a8b1f234e066b7f276777a87a3afe8a",
    "admincenter/accounts.py": "d14f5eaf6cd9b2fb0522aa5db30205df07e57d80ec874390c0416631d03a9d72",
    "admincenter/app.py": "7c141336b4a4a8f7c9e8142858db18ad44413a2a99962d29c9416608de60cf86",
    "admincenter/fiscal_contract.py": "5ca832f76f054ca7b3dd53e6ad9aad6f70b44f9faf4fc576dc86da444772b5ae",
    "admincenter/fiscal_ledger.py": "f0862cff3fdcf51098f2548c4d9399736c8fed788f26e5739a27751ab8e5d5a0",
    "admincenter/keys.py": "67e098aa979af9fe86a2e249604f822c7f3ed311e191590b240d23dc1f5c3cd7",
    "admincenter/mailer.py": "7fa45ceb5918634991734d84272b9dfeed88622aa8bb74a52fd6d39ee60ef3bd",
    "admincenter/mobile_authority.py": "7117ca418df09fb764d6ea6d4dedfbedb97798888dd086f2770e11f99a052034",
    "admincenter/mobile_status.py": "a2021a8094a7b6883f73107412ec759f9a74a5f6a29c2b53dfbd66f2062d950a",
    "admincenter/personal_checkout.py": "b7b3ba5fe3fd6218c856f8a13bdc0b9faf539413f1b1a8444c2fb96ea4079db7",
    "admincenter/personal_relay.py": "e54adbb7ec7b93b1b5c16c70ec81bc02b40cbdedae79b1c1eda331071ccca122",
    "admincenter/reconciliation.py": "0980236ceb9522257f0fcb628be21296e1ff4e7aaf2ec32a861e52a3893f241e",
    "admincenter/relay.py": "9cf52897f5aefbc47ebd2a8f7b5bb6536c532bf3a9bb441930d390ef7c23d974",
    "admincenter/renew.py": "c195dcd3cdbcbb6054ad061776b1495f73a98164492feefd3758b689a810edf1",
    "admincenter/robokassa_checkout_fixture.py": "279dd2248d9b0c13b168899c51c0edf93e67133b0d961ec36fa67e11c6420d04",
    "admincenter/robokassa_contract.py": "a9b384a2b447204be912d6519aa19d1442e54235e9478ae59ce8deaf1c01d7fb",
    "admincenter/shared_link_sync.py": "bb0dc0ce74acd6713ff09bf80dc1aed6b57bc674f98f11e83f1adb7e45a556a9",
    "admincenter/staff.py": "7e0267c7176e9cd38a22f21bfc107c7f848bb7cf04d4a93514624e56b26aa79d",
    "admincenter/staff_mfa.py": "f7f72551cfb394555026618d744632661f718f6b21e83860a00b9ee2715db0ad",
    "admincenter/staff_pages.py": "3650a5ea261c00aa163997b24582d73d024ae957b53eff0e68a86df0a4de91d4",
    "admincenter/static/account.css": "f640da3c33c25f39080fa189e0eeabf77f7df8ee7a44751865f5022532722d61",
    "admincenter/static/account_cabinet.js": "38c7e0be969af247128787cede06a027522921d9830769d0b92dd4835f59f0dc",
    "admincenter/static/account_challenge.js": "a2ff31b2cb7f7b77e94bbb50b1b88b30f67484f8aff7b50bf867c8934cd0272d",
    "admincenter/static/staff.css": "a798e8c27d3230870bec1e46a835aab8cb2ac177a6703f020ceba5ae0d701ad8",
    "admincenter/static/staff.js": "1b0667481281084d4a46e7818654d1fe6b8c8266ccb21b736e66c8e894686aeb",
    "admincenter/storage.py": "56e38d31d9a1e8001f135ef3e52c75f4cbb9f0d448b1180783a1e90e6fd66b9f",
    "admincenter/support_reports.py": "96808aca02c635e1b0e36471aa466fac61a684238f1a4158bcc475cf0f5ea542",
    "admincenter/web_auth.py": "9b0248952708cfbdff095ef43413a56dc308685e36ea04d0800a3690cb839132",
    "admincenter/yookassa.py": "c6580d4684138167716a388cd1734a6a5558d29833c5607067bcf6cf1dacb0fe",
    "deploy/courtstaff-pilot.service.example": "5446f503bc3a51a25a6d8233ccfb814cf88d0e90ba5f48124d470933526b66f9",
    "deploy_preflight.py": "384094422fa15dcdf0367df14d81ba871ee6c4f7ba6010b63209ebf82815116c",
    "deploy_readiness.py": "8c0a50e6960f7c0ea178067b19144e6f22fda21982a6be633b55424e09b439b1",
    "private_staff_gunicorn.py": "f093d038f7fd0be44ff3f22d726204e4a14e431c71eb6a970c0300977079f404",
    "private_staff_pilot.py": "e283ef1fc5e63e2375933506c0163b8ae4869f4c139ada6814936dbe03ab4b8d",
    "private_staff_run.py": "36339c016cd3fcb11c6d2351e057de9a8596e1416250828f13a6911a5a5153c6",
    "requirements.txt": "0a4f6b55ca1a41ae7ca31c3969506859690b59b75714e547aed6407a941896ec"
}

class Refused(Exception):
    pass

def require(condition):
    if not condition:
        raise Refused("SYNTHETIC_BOOTSTRAP_REFUSED")

def directory_metadata(m, owner, group, modes):
    return stat.S_ISDIR(m.st_mode) and m.st_uid == owner and m.st_gid == group and stat.S_IMODE(m.st_mode) in modes

def ancestor_metadata(m):
    return stat.S_ISDIR(m.st_mode) and m.st_uid == 0 and not m.st_mode & 0o022

def check_empty(names):
    require(not list(names))

def write_new(dirfd, name, data, uid, gid):
    require(name in STATE_NAMES + CONFIG_NAMES)
    # O_EXCL prevents overwrite; O_NOFOLLOW also refuses symlinks.
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=dirfd)
    try:
        os.fchmod(fd, 0o600)
        os.fchown(fd, uid, gid)
        with os.fdopen(fd, "wb", closefd=False) as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        m = os.fstat(fd)
        require(stat.S_ISREG(m.st_mode) and m.st_nlink == 1 and m.st_uid == uid and m.st_gid == gid
                and stat.S_IMODE(m.st_mode) == 0o600 and m.st_size == len(data))
    finally:
        os.close(fd)

def check_rooted_source(path):
    # Verify exact 37-file server subtree; operator separately validates archive and docs.
    for p in (Path("/"), Path("/opt"), Path("/opt/courtstaff"), path):
        require(ancestor_metadata(p.lstat()))
    seen=set()
    for p in path.rglob("*"):
        m = p.lstat()
        require(m.st_uid == 0 and not m.st_mode & 0o022 and
                (stat.S_ISDIR(m.st_mode) or stat.S_ISREG(m.st_mode)))
        if stat.S_ISREG(m.st_mode):
            rel=p.relative_to(path).as_posix()
            require(rel in SOURCE_SHA256 and m.st_nlink==1 and m.st_size<=2_000_000)
            require(hashlib.sha256(p.read_bytes()).hexdigest()==SOURCE_SHA256[rel])
            seen.add(rel)
    require(seen==set(SOURCE_SHA256))

def require_no_service_processes(uid, proc=Path("/proc")):
    # Operator must also hold exclusive control and ensure no service can restart.
    for p in proc.iterdir():
        if not p.name.isdigit():
            continue
        try:
            lines=(p/"status").read_bytes().splitlines()
        except FileNotFoundError:
            continue  # process exited while inspecting it
        values=[line.split()[1:] for line in lines if line.startswith(b"Uid:")]
        require(len(values)==1 and len(values[0])==4 and all(v.isdigit() for v in values[0]))
        require(uid not in [int(v) for v in values[0]])

def bounded_wait(pid,wait=None,monotonic=time.monotonic,sleep=time.sleep):
    wait=os.waitpid if wait is None else wait
    deadline=monotonic()+BOOTSTRAP_CHILD_DEADLINE_SECONDS
    while True:
        finished,result=wait(pid,os.WNOHANG)
        if finished==pid:
            return result
        require(finished==0 and monotonic()<deadline)
        sleep(0.1)
    # Timeout refuses admission; no process is killed and env is never installed.

def protected_material():
    from cryptography import x509
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.ec import generate_private_key, SECP256R1
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    def pem(key):
        return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    signer = Ed25519PrivateKey.generate()
    spki = signer.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    tls = generate_private_key(SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,HOST)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(tls.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]),critical=False)
            .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
            .sign(tls,hashes.SHA256()))
    return (pem(signer),pem(tls),cert.public_bytes(serialization.Encoding.PEM),
            hashlib.sha256(spki).hexdigest(),cert.fingerprint(hashes.SHA256()).hex(),
            Fernet.generate_key().decode("ascii"))

def service_env(signer_pin, tls_pin, fernet):
    require(re.fullmatch(r"[a-f0-9]{64}",signer_pin) is not None)
    require(re.fullmatch(r"[a-f0-9]{64}",tls_pin) is not None)
    require(re.fullmatch(r"[A-Za-z0-9_-]{43}=",fernet) is not None)
    return {
        "COURTMON_PRIVATE_STAFF_STAGE": STAGE,
        "COURTMON_LICENSE_MODE": "production",
        "ADMINCENTER_DB": (STATE / STATE_NAMES[0]).as_posix(),
        "LICENSE_PRIVATE_KEY": (CONFIG / CONFIG_NAMES[0]).as_posix(),
        "PUBLIC_BASE_URL": ORIGIN,
        "STAFF_DASHBOARD_ENABLED": "1",
        "STAFF_MFA_FERNET_KEY": fernet,
        "COURTMON_LICENSE_PUBLIC_KEY_SHA256": signer_pin,
        "COURTMON_STAFF_TLS_CERT_SHA256": tls_pin,
    }

def encode_env(env):
    # Values from generated material/fixed constants only; no shell interpolation.
    require(all(re.fullmatch(r"[A-Z0-9_]+",k) and re.fullmatch(r"[A-Za-z0-9_./:=+-]+",v) for k,v in env.items()))
    return ("\n".join(k+"="+v for k,v in env.items())+"\n").encode("ascii")

def deny_network(event, args):
    if event in {"socket.connect","socket.bind","socket.sendto","socket.getaddrinfo","socket.gethostbyname","socket.gethostbyaddr","socket.getnameinfo","subprocess.Popen","os.system"}:
        raise PermissionError("offline synthetic bootstrap only")

def child_bootstrap(uid,gid,env):
    # No user secrets may survive as argv/output/logs; only protected fixture DB
    # stores password hashes/encrypted TOTP seeds. Generated passwords are discarded.
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    require(os.getuid()==os.geteuid()==uid and os.getgid()==os.getegid()==gid)
    require(not os.getgroups())
    sys.path.insert(0,str(SOURCE))
    sys.addaudithook(deny_network)
    os.environ.clear()
    os.environ.update({k:v for k,v in env.items() if k in {"LICENSE_PRIVATE_KEY","PUBLIC_BASE_URL","STAFF_DASHBOARD_ENABLED","STAFF_MFA_FERNET_KEY"}})
    os.environ["COURTMON_LICENSE_MODE"]="development"
    from admincenter import create_app
    from admincenter.staff_mfa import totp_for
    import private_staff_pilot as pilot
    require(pilot.DB==STATE/STATE_NAMES[0] and pilot.SIGNER==CONFIG/CONFIG_NAMES[0]
            and pilot.CERT==CONFIG/CONFIG_NAMES[1] and pilot.TLS_KEY==CONFIG/CONFIG_NAMES[2]
            and pilot.ORIGIN==ORIGIN and pilot.STAGE==STAGE)
    db=pilot.DB
    passwords={email:secrets.token_urlsafe(32) for email in pilot._IDENTITIES}
    require(len(set(passwords.values()))==3)
    app=create_app(db,public_base_url=ORIGIN)
    seeds={}
    try:
        accounts=app.config["ACCOUNTS"]
        _,token=accounts.challenge(pilot._IDENTITIES[2],"register","synthetic")
        accounts.complete_challenge(token,passwords[pilot._IDENTITIES[2]],"register","synthetic")
        del token
        staff=app.config["STAFF"]
        for email,role in zip(pilot._IDENTITIES[:2],("owner","support")):
            seeds[email]=staff.create_staff(email,passwords[email],role)
        with accounts.db:
            accounts.db.execute("CREATE TABLE _courtmon_private_staff_marker(kind TEXT NOT NULL)")
            accounts.db.execute("INSERT INTO _courtmon_private_staff_marker VALUES (?)",(pilot.MARKER,))
    finally:
        app.config["STORE"].close_current()
    os.environ.clear()
    os.environ.update(env)
    require(pilot._marked_fixture(db))
    admitted=pilot._build_admitted(db,pilot.SIGNER,pilot.CERT,pilot.TLS_KEY)
    try:
        for email,role in zip(pilot._IDENTITIES[:2],("owner","support")):
            c=admitted.test_client()
            seed=seeds[email]
            otp=totp_for(base64.b32decode(seed+"="*((-len(seed))%8)),int(time.time())//30)
            h={"Origin":ORIGIN}
            require(c.post("/api/staff/login",base_url=ORIGIN,headers=h,
                          json={"email":email,"password":passwords[email],"otp":otp}).status_code==200)
            page=c.get("/staff",base_url=ORIGIN)
            require(page.status_code==200 and b"data-private-readonly" in page.data)
            require(c.get("/api/staff/payments",base_url=ORIGIN).status_code==(200 if role=="owner" else 403))
            require(c.post("/api/staff/accounts/1/license",base_url=ORIGIN,headers=h,json={}).status_code==404)
            match=re.search(rb'name="court-staff-csrf" content="([a-f0-9]{64})"',page.data)
            require(match is not None)
            h["X-Court-Staff-CSRF"]=match.group(1).decode("ascii")
            require(c.post("/api/staff/logout",base_url=ORIGIN,headers=h,json={}).status_code==200)
            require(c.get("/api/staff/me",base_url=ORIGIN).status_code==401)
    finally:
        admitted.config["STORE"].close_current()
    require(pilot._marked_fixture(db))
    # No credentials are returned or persisted as plaintext, no active sessions.
    passwords.clear()
    seeds.clear()

def main():
    require(sys.platform=="linux" and os.getuid()==os.geteuid()==0
            and sys.flags.isolated and sys.flags.dont_write_bytecode
            and sys.argv[1:]==[CONFIRM])
    import pwd, grp, resource
    # Fail closed unless running from separately reviewed dedicated venv.
    require(Path(sys.prefix).resolve()==Path("/opt/courtstaff/.venv").resolve())
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    os.umask(0o077)
    user=pwd.getpwnam("courtstaff")
    group=grp.getgrnam("courtstaff")
    require(user.pw_uid>0 and user.pw_gid==group.gr_gid and group.gr_gid>0)
    uid,gid=user.pw_uid,user.pw_gid
    require((uid,gid)==(EXPECTED_UID,EXPECTED_GID))
    require(set(os.getgrouplist("courtstaff",gid))=={gid})
    require_no_service_processes(uid)
    # Dedicated state/config directories must be empty, no adoption of prior state.
    for p in (Path("/"),Path("/var"),Path("/var/lib"),Path("/etc")):
        require(ancestor_metadata(p.lstat()))
    check_rooted_source(SOURCE)
    sf=os.open(STATE,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    cf=os.open(CONFIG,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        require(directory_metadata(os.fstat(sf),uid,gid,{0o700}))
        require(directory_metadata(os.fstat(cf),0,gid,{0o750,0o710}))
        check_empty(os.listdir(sf))
        check_empty(os.listdir(cf))
        signer,tls,cert,pin,tls_pin,fernet=protected_material()
        env=service_env(pin,tls_pin,fernet)
        write_new(cf,CONFIG_NAMES[0],signer,uid,gid)
        write_new(cf,CONFIG_NAMES[1],cert,uid,gid)
        write_new(cf,CONFIG_NAMES[2],tls,uid,gid)
        write_new(sf,STATE_NAMES[0],b"",uid,gid)
        os.fsync(sf)
        os.fsync(cf)
        # Env is written LAST; failure leaves a nonadmitted partial state for
        # explicit offline inspection, not cleanup, overwrite or a retry.
        pid=os.fork()
        if pid==0:
            try:
                os.close(sf);os.close(cf)
                with open(os.devnull,"wb") as silent:
                    os.dup2(silent.fileno(),1);os.dup2(silent.fileno(),2)
                child_bootstrap(uid,gid,env)
                os._exit(0)
            except BaseException:
                os._exit(2)
        result=bounded_wait(pid)
        require(os.WIFEXITED(result) and os.WEXITSTATUS(result)==0)
        # Ensure no unexpected artifacts/sidecars; do not remove anything.
        require(set(os.listdir(sf))==set(STATE_NAMES))
        require(set(os.listdir(cf))==set(CONFIG_NAMES[:3]))
        write_new(cf,CONFIG_NAMES[3],encode_env(env),0,0)
        os.fsync(cf)
        os.fsync(sf)
    finally:
        os.close(sf);os.close(cf)

if __name__=="__main__":
    try:
        main()
    except BaseException:
        print('{"ready":false}',flush=True)
        raise SystemExit(2)
    print('{"ready":true}',flush=True)
