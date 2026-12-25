"""One-shot unprivileged Linux acceptance of the existing synthetic buyer app.

No new route, no production service, no bank JWT/credential/transport.
Only the existing /api/health is exposed on an ephemeral loopback socket.
All authenticated buyer acceptance takes place through Flask's in-process
test client, and all provider calls are denied. Exact source manifest is
checked by the separate runbook before invocation.
"""
import http.client
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone

def _require(condition):
    if not condition:
        raise RuntimeError("SYNTHETIC_ACCEPTANCE_FAILED")

def _environment_ok():
    if (sys.platform!="linux" or os.geteuid()==0 or sys.version_info[:2]!=(3,12)
            or sys.argv[1:]!=["--synthetic-start-stop"]):
        return False
    forbidden_prefixes=("TOCHKA_","PAYMENT_","YOOKASSA_","ROBOKASSA_","ACCOUNT_SMTP_","STAFF_")
    forbidden_names={"LICENSE_PRIVATE_KEY","WEBHOOK_SECRET","ADMINCENTER_DB","PUBLIC_BASE_URL",
                     "GUNICORN_CMD_ARGS","COURTMON_VPS_DEPLOYMENT_STAGE"}
    return (os.environ.get("COURTMON_LICENSE_MODE","development")=="development"
            and not any(v for k,v in os.environ.items()
                if k in forbidden_names or k.startswith(forbidden_prefixes)))

def _audit(fixture, state):
    """Defense-in-depth for the standalone fixture process, not a sandbox."""
    def guard(event,args):
        if event=="sqlite3.connect":
            _require(os.fspath(args[0])==str(fixture))
        if event in ("subprocess.Popen","os.system","os.exec","os.posix_spawn"):
            raise RuntimeError("SYNTHETIC_ACCEPTANCE_PROCESS_DENIED")
        if event=="socket.__new__":
            _require(args[1]==socket.AF_INET)
        elif event=="socket.bind":
            address=args[1]
            _require(type(address) is tuple and address==("127.0.0.1",0))
        elif event=="socket.connect":
            address=args[1]
            _require(type(address) is tuple and address==("127.0.0.1",state.get("port")))
        elif event in ("socket.getaddrinfo","socket.gethostbyname","socket.gethostbyaddr"):
            _require(args[0]=="127.0.0.1")
        elif event in ("socket.sendto","socket.getnameinfo"):
            raise RuntimeError("SYNTHETIC_ACCEPTANCE_NETWORK_DENIED")
    sys.addaudithook(guard)

def _client_smoke(app):
    from admincenter.versioned_tariff import publish_synthetic_version
    from admincenter.web_auth import SESSION_COOKIE,csrf_for
    from admincenter.synthetic_tariff_cabinet import FLAG
    origin="https://license.example.invalid"
    st=app.config["STORE"]
    ac=app.config["ACCOUNTS"]
    _require(app.config[FLAG] is True and not app.config["WEBHOOK_SECRET"])
    now=ac.now()
    when=datetime.fromtimestamp(now,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    publish_synthetic_version(st.conn,version=1,amount_minor=200000,policy_id="synthetic-v1",
                              published_at=when,effective_at=when)
    email="buyer@example.invalid"
    password="synthetic-only-password"
    _,challenge=ac.challenge(email,"register","synthetic")
    ac.complete_challenge(challenge,password,"register","synthetic")
    owner=ac._account(email)
    _require(owner["trial_until"]-now==7*86400)
    firm=owner["firm_id"]
    prior=st.firm(firm)
    client=app.test_client()
    login=client.post("/api/account/browser/login",base_url=origin,headers={"Origin":origin},
                      json={"email":email,"password":password})
    _require(login.status_code==200)
    cookie=client.get_cookie(SESSION_COOKIE,domain="license.example.invalid")
    _require(cookie is not None)
    _require(client.get("/account",base_url=origin).status_code==200)
    for asset in ("account.css","account_cabinet.js","account_challenge.js"):
        _require(client.get("/static/"+asset,base_url=origin).status_code==200)
    headers={"Origin":origin,"X-Court-CSRF":csrf_for(cookie.value)}
    profile=client.get("/api/account/me",base_url=origin)
    _require(profile.status_code==200)
    initial=profile.json
    _require(initial["auto_renew"] is False and initial["auto_renew_allowed"] is False
             and initial["legacy_auto_renew_consent"] is False and initial["next_charge_at"] is None
             and initial["new_checkout_available"] is False)
    _require(client.post("/api/account/autorenew",base_url=origin,headers=headers,
            json={"enabled":True,"amount":"2000.00","period_days":30,"paid_until":initial["paid_until"]}).status_code==503)
    _require(client.post("/api/account/checkout",base_url=origin,headers=headers,
            json={"order_id":str(uuid.uuid4()),"save_payment_method":True}).status_code==503)
    from admincenter.storage import ManualRenewalOnly
    for attempt in (lambda:st.set_personal_auto_renew(firm,True),
                    lambda:st.create_payment_order(str(uuid.uuid4()),firm,"synthetic-shop","2000.00",30,save_method=True)):
        try: attempt()
        except ManualRenewalOnly: pass
        else: raise RuntimeError("SYNTHETIC_ACCEPTANCE_MANUAL_POLICY_FAILED")
    quote=client.post("/api/account/tariff-preview/quote",base_url=origin,headers=headers,json={})
    _require(quote.status_code==200)
    q=quote.json
    _require(q["amount_minor"]==200000 and q["period_days"]==30 and q["can_pay"] is False)
    echo={k:q[k] for k in ("quote_id","version","amount_minor","currency","period_days","effective_at")}
    order=str(uuid.uuid4())
    accept=client.post("/api/account/tariff-preview/accept",base_url=origin,headers=headers,
            json={"order_id":order,"acknowledgement":echo,"confirmed":True})
    _require(accept.status_code==200)
    reference=accept.json["local_confirmation"]
    _require(reference["reference"]==order and reference["can_pay"] is False
             and reference["confirmation_url"] is None and reference["amount"]=="2000.00")
    page=client.get("/account/tariff-preview/order/"+order,base_url=origin)
    _require(page.status_code==200)
    _require(client.post("/api/webhook/payment",base_url=origin,json={"provider":"tochka"}).status_code==503)
    _require(st.firm(firm)==prior and st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0)
    _require(st.payment_order(order)["save_method"]==0 and st.payment_order(order)["credited_until"] is None)
    # Historical rows are created in this artificial DB only; verify the
    # actual scheduler entry point skips them before any provider call.
    from admincenter.renew import run_auto_renew
    import hashlib
    synthetic_method="fixture-old-method"
    st.conn.execute("UPDATE firms SET auto_renew=1,saved_payment_method_id=?,saved_payment_method_type='sbp' WHERE id=?",
                    (synthetic_method,firm))
    st.conn.execute("INSERT INTO personal_renew_consents(firm_id,amount,period_days,method_fingerprint,agreed_at) VALUES(?,?,?,?,?)",
                    (firm,"2000.00",30,hashlib.sha256(synthetic_method.encode()).hexdigest(),when))
    st.conn.commit()
    legacy=client.get("/api/account/me",base_url=origin).json
    _require(legacy["auto_renew"] is False and legacy["auto_renew_allowed"] is False
             and legacy["legacy_auto_renew_consent"] is True and legacy["next_charge_at"] is None)
    def denied_create(*args,**kwargs):
        raise RuntimeError("SYNTHETIC_ACCEPTANCE_PROVIDER_DENIED")
    result=run_auto_renew(st,fetch=denied_create,now=datetime.fromtimestamp(now,timezone.utc))
    _require(result==[{"firm_id":firm,"status":"manual_renewal_required","skipped":True}])
    _require(st.conn.execute("SELECT COUNT(*) FROM renew_payments").fetchone()[0]==0)
    revoke=client.post("/api/account/autorenew",base_url=origin,headers=headers,json={"enabled":False})
    _require(revoke.status_code==200 and revoke.json["legacy_auto_renew_consent"] is False
             and revoke.json["auto_renew"] is False)
    _require(st.firm(firm)["paid_until"]==prior["paid_until"]
             and st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0]==0
             and st.conn.execute("SELECT COUNT(*) FROM personal_renew_consents").fetchone()[0]==1)
    st.close_current()

def _local_health(app,state):
    from werkzeug.serving import WSGIRequestHandler,make_server
    class SilentHandler(WSGIRequestHandler):
        def log(self,*args,**kwargs):
            pass
    def health_only(environ,start_response):
        # No proxy/public route or payment POST can reach Flask through the
        # listener. The health path exists in the exact application already.
        if (environ.get("REMOTE_ADDR")!="127.0.0.1" or environ.get("PATH_INFO")!="/api/health"
                or environ.get("QUERY_STRING") or environ.get("REQUEST_METHOD")!="GET"):
            start_response("404 Not Found",[("Content-Length","0"),("Cache-Control","no-store")])
            return [b""]
        return app(environ,start_response)
    server=make_server("127.0.0.1",0,health_only,request_handler=SilentHandler)
    state["port"]=server.server_port
    worker=threading.Thread(target=server.serve_forever,daemon=True)
    worker.start()
    def request(method,path):
        c=http.client.HTTPConnection("127.0.0.1",state["port"],timeout=2)
        try:
            c.request(method,path)
            r=c.getresponse()
            return r.status,r.read(4096)
        finally:c.close()
    try:
        _require(worker.is_alive())
        status,body=request("GET","/api/health")
        _require(status==200 and json.loads(body)["ok"] is True)
        for method,path in (("POST","/api/health"),("GET","/api/pubkey"),
                            ("GET","/account"),("POST","/api/webhook/payment"),
                            ("GET","/api/health?x=1")):
            _require(request(method,path)[0]==404)
    finally:
        server.shutdown()
        worker.join(timeout=3)
        server.server_close()
    _require(not worker.is_alive())
    try:
        request("GET","/api/health")
    except (ConnectionRefusedError,ConnectionResetError):
        return
    raise RuntimeError("SYNTHETIC_ACCEPTANCE_STOP_FAILED")

def run():
    _require(_environment_ok())
    os.umask(0o077)
    # All flags are process-local. Do not inherit host credentials or reuse
    # a real DB/key. The ephemeral key is generated in memory, never saved.
    os.environ.update(COURTMON_LICENSE_MODE="development",PAYMENT_VERSIONED_TARIFF_SYNTHETIC="1",
                      PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC="1")
    root=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(root))
    with tempfile.TemporaryDirectory(prefix="cm-tochka-acceptance-",dir="/tmp") as work:
        fixture=Path(work)/"synthetic.sqlite"
        state={}
        _audit(fixture,state)
        from unittest.mock import patch
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from admincenter import keys
        from admincenter.app import create_app
        def deny(*a,**kw):
            raise RuntimeError("SYNTHETIC_ACCEPTANCE_PROVIDER_DENIED")
        with patch.object(keys,"load_private",return_value=Ed25519PrivateKey.generate()):
            fixed=int(time.time())
            app=create_app(fixture,public_base_url="https://license.example.invalid",
                           yookassa_create=deny,yookassa_fetch=deny,account_clock=lambda:fixed)
            try:
                _client_smoke(app)
                _local_health(app,state)
            finally:app.config["STORE"].close_current()

def main():
    report={"synthetic_only":True,"buyer_no_credit":False,"loopback_start_health_stop":False,
            "bank_network_used":False,"payment_ready":False,"manual_sbp_policy":False}
    try:
        run()
        report.update(buyer_no_credit=True,loopback_start_health_stop=True,manual_sbp_policy=True)
    except Exception:
        print(json.dumps(report,separators=(",",":")))
        return 2
    print(json.dumps(report,separators=(",",":")))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
