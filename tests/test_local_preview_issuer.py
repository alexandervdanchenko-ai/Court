"""Real synthetic account lease over loopback TLS, no production trust."""
import sys
import threading
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"server"))
from courtmon import build_config as cfg, license as lic, preview_tls
from tools.packaging import local_preview_issuer as issuer
from tools.packaging.generate_build_config import render


def test_preview_build_fail_closed():
    _, ca = issuer.create_tls()
    cfg.validate_local_preview(True, ca, True, cfg.PREVIEW_SERVER)
    for args in (
        (True, ca, False, cfg.PREVIEW_SERVER),
        (True, ca, True, "https://license.example.invalid"),
        (True, ca, True, cfg.PREVIEW_SERVER, b"x", "https://updates.invalid/x"),
        (True, ca, True, cfg.PREVIEW_SERVER, b"", "", True),
        (False, ca, True, "https://license.example.invalid"),
        (False, b"", True, cfg.PREVIEW_SERVER),
        (True, b"not a certificate", True, cfg.PREVIEW_SERVER),
    ):
        with pytest.raises(Exception):
            cfg.validate_local_preview(*args)
    txt=render(b"public-only",cfg.PREVIEW_SERVER,commercial=True,local_preview_ca=ca)
    assert "LOCAL_PREVIEW_BUILD = True" in txt and "PRIVATE KEY" not in txt
    normal=render(b"public-only","https://license.example.invalid",commercial=True)
    assert "LOCAL_PREVIEW_BUILD = False" in normal


def test_scoped_ca_is_not_used_in_normal_build(monkeypatch):
    monkeypatch.setattr(cfg,"LOCAL_PREVIEW_BUILD",False)
    with preview_tls.account_verify("https://license.example.invalid","/api/account/desktop/login") as verify:
        assert verify is None


def test_loopback_genuine_signed_trial_and_restricted_endpoints(tmp_path, monkeypatch):
    from admincenter import keys
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from werkzeug.serving import make_server
    key=Ed25519PrivateKey.generate()
    pub=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
    monkeypatch.setattr(keys,"load_private",lambda:key)
    tls,ca=issuer.create_tls()
    password="synthetic-preview-only-password"
    app=issuer.account_app(tmp_path/"local.db",password)
    server=make_server(issuer.HOST,0,issuer.desktop_only(app),threaded=False,ssl_context=tls)
    port=server.server_port
    url=f"https://127.0.0.1:{port}"
    monkeypatch.setattr(issuer,"PORT",port)
    monkeypatch.setattr(cfg,"PREVIEW_SERVER",url)
    monkeypatch.setattr(cfg,"LOCAL_PREVIEW_BUILD",True)
    monkeypatch.setattr(cfg,"LOCAL_PREVIEW_CA_PEM",ca)
    monkeypatch.setattr(cfg,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(cfg,"DEFAULT_SERVER",url)
    monkeypatch.setattr(cfg,"UPDATE_PUBLIC_KEY_PEM",b"")
    monkeypatch.setattr(cfg,"UPDATE_MANIFEST_URL","")
    monkeypatch.setattr(cfg,"PERSONAL_MOBILE_EXPERIMENT",False)
    monkeypatch.setattr(lic,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(lic,"DEFAULT_SERVER",url)
    monkeypatch.setattr(lic,"SERVER_PUBLIC_KEY_PEM",pub)
    t=threading.Thread(target=server.serve_forever)
    t.start()
    try:
        # Trust remains ordinary TLS verification; not bypassed by loopback.
        with requests.Session() as session:
            session.trust_env=False
            with pytest.raises(requests.exceptions.SSLError):
                session.post(url+"/api/account/desktop/login",json={},timeout=2)
        iid="a"*32
        status,result=lic._account_post(None,"/api/account/desktop/login",
                                      {"email":issuer.EMAIL,"password":password,"install_id":iid})
        assert status==200 and result["state"]=="active"
        payload=lic.verify_blob(result["license"])
        assert payload and payload["install_id"]==iid and payload["account_kind"]=="personal"
        status,lease=lic._account_post(None,"/api/account/desktop/lease",{"install_id":iid}, token=result["token"])
        assert status==200 and lic.verify_blob(lease["license"])
        with preview_tls.account_verify(url,"/api/account/desktop/login") as trust, requests.Session() as session:
            session.trust_env=False
            for path in ("/api/account/register","/api/account/checkout","/api/webhook/yookassa",
                         "/api/support/report","/api/relay/push","/admin"):
                assert session.post(url+path,json={},verify=trust,timeout=2).status_code==404
        with pytest.raises(ValueError):
            with preview_tls.account_verify("https://unexpected.invalid","/api/account/desktop/login"):
                pytest.fail("untrusted origin accepted")
        # A wrong CA must fail verified TLS even though the issuer is local.
        _, wrong=issuer.create_tls()
        monkeypatch.setattr(cfg,"LOCAL_PREVIEW_CA_PEM",wrong)
        with pytest.raises(requests.exceptions.SSLError):
            lic._account_post(None,"/api/account/desktop/lease",{"install_id":iid},token=result["token"])
    finally:
        server.shutdown()
        t.join(timeout=5)
        server.server_close()


def test_preview_never_imports_real_settings(monkeypatch):
    from courtmon import personal_settings_import as imp, product_scope
    monkeypatch.setattr(cfg,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(cfg,"LOCAL_PREVIEW_BUILD",True)
    monkeypatch.setattr(imp,"_require_windows",lambda:None)
    monkeypatch.setattr(imp,"_local_root",lambda:pytest.fail("Preview attempted real import path access"))
    assert product_scope.product_name()=="CourtMonitor-local-preview"
    assert product_scope.home_env()=="COURTMON_LOCAL_PREVIEW_HOME"
    with pytest.raises(imp.SettingsImportError,match="Локальное превью"):
        imp.import_settings("source.db","new",source_is_copy=True,apply=True)
