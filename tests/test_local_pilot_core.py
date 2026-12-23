"""No actual server, real profile, or network: local-pilot compile trust contract."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest


def _ca():
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic Pilot CA")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
            .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True)
            .sign(key,hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM)


def _pub():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def test_pilot_fixed_trust_and_public_only():
    from courtmon import build_config as c
    ca = _ca(); package = _pub()
    c.validate_local_pilot(True,ca,True,c.LOCAL_PILOT_SERVER,package,c.LOCAL_PILOT_MANIFEST,False)
    for args in (
        (False,ca,True,c.LOCAL_PILOT_SERVER,package,c.LOCAL_PILOT_MANIFEST,False),
        (False,b"",True,c.LOCAL_PILOT_SERVER,package,"",False),
        (True,ca,False,c.LOCAL_PILOT_SERVER,package,c.LOCAL_PILOT_MANIFEST,False),
        (True,ca,True,"https://outside.invalid",package,c.LOCAL_PILOT_MANIFEST,False),
        (True,ca,True,c.LOCAL_PILOT_SERVER,package,"https://outside.invalid/meta",False),
        (True,ca,True,c.LOCAL_PILOT_SERVER,package,c.LOCAL_PILOT_MANIFEST,True),
        (True,ca+ca,True,c.LOCAL_PILOT_SERVER,package,c.LOCAL_PILOT_MANIFEST,False),
    ):
        with pytest.raises(Exception): c.validate_local_pilot(*args)


def test_generator_pilot_config_requires_explicit_fixed_origin(tmp_path):
    from courtmon import build_config as c
    from tools.packaging.generate_build_config import write_config
    lic = tmp_path/"license.pem"; lic.write_bytes(_pub())
    update=tmp_path/"package.pem"; update.write_bytes(_pub())
    ca=tmp_path/"ca.pem"; ca.write_bytes(_ca())
    output=tmp_path/"_build.py"
    write_config(lic,c.LOCAL_PILOT_SERVER,True,output,65100,update,c.LOCAL_PILOT_MANIFEST,False,True,ca)
    generated={}; exec(compile(output.read_bytes(),str(output),"exec"),generated)
    assert generated["LOCAL_PILOT_BUILD"] is True
    assert generated["LOCAL_PILOT_CA_PEM"] == ca.read_bytes()
    with pytest.raises(ValueError):
        write_config(lic,c.LOCAL_PILOT_SERVER,True,output,65100,update,c.LOCAL_PILOT_MANIFEST,False,False,ca)
    assert generated["SERVER_PUBLIC_KEY_PEM"] == lic.read_bytes()


@pytest.fixture
def pilot(monkeypatch):
    from courtmon import build_config as c
    monkeypatch.setattr(c,"LOCAL_PILOT_BUILD",True)
    monkeypatch.setattr(c,"LOCAL_PILOT_CA_PEM",_ca())
    monkeypatch.setattr(c,"COMMERCIAL_BUILD",True)
    monkeypatch.setattr(c,"DEFAULT_SERVER",c.LOCAL_PILOT_SERVER)
    monkeypatch.setattr(c,"UPDATE_PUBLIC_KEY_PEM",_pub())
    monkeypatch.setattr(c,"UPDATE_MANIFEST_URL",c.LOCAL_PILOT_MANIFEST)
    monkeypatch.setattr(c,"PERSONAL_MOBILE_EXPERIMENT",False)
    return c


def test_pilot_profile_is_fixed_and_separate(pilot,tmp_path,monkeypatch):
    from courtmon import paths,product_scope as s
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))
    monkeypatch.setattr(paths,"documents_dir",lambda:tmp_path/"Documents")
    for key in ("COURTMON_LOCAL_PILOT_HOME","COURTMON_HOME","COURTMON_COMMERCIAL_HOME"):
        monkeypatch.delenv(key,raising=False)
    assert s.product_name()=="CourtMonitor-local-pilot"
    assert s.app_user_model_id()=="Danchenko.CourtMonitor.LocalPilot"
    assert paths.app_dir()==tmp_path/"CourtMonitor-local-pilot-data"
    assert not (tmp_path/"CourtMonitor").exists()
    assert not (tmp_path/"CourtMonitor-commercial").exists()
    monkeypatch.setenv(s.home_env(),str(tmp_path/"wrong"))
    with pytest.raises(paths.ProfilePathError): paths.app_dir()
    assert not (tmp_path/"wrong").exists()


def test_pilot_tls_only_exact_account_routes(pilot):
    from courtmon.pilot_tls import account_verify
    with account_verify(pilot.LOCAL_PILOT_SERVER,"/api/account/desktop/login",{"email":"test@example.invalid"}) as path:
        assert Path(path).read_bytes()==pilot.LOCAL_PILOT_CA_PEM
    assert not Path(path).exists()
    for server,endpoint,body in (
        ("https://outside.invalid","/api/account/desktop/login",{}),
        (pilot.LOCAL_PILOT_SERVER,"/api/admin",{}),
        (pilot.LOCAL_PILOT_SERVER,"/api/account/desktop/login",{"email":"real@example.com"}),
    ):
        with pytest.raises(ValueError):
            with account_verify(server,endpoint,body): pass


def test_pilot_checkout_never_grants_license_from_mock_receipt(pilot,monkeypatch):
    from courtmon import license as lic,pilot_cabinet as cabinet
    import uuid
    db=object()
    monkeypatch.setattr(lic,"_secure_account_token",lambda d:"synthetic")
    monkeypatch.setattr(lic,"install_id",lambda d:"test-install")
    calls=[]
    def mock(d,endpoint,body,token=None):
        calls.append((endpoint,body,token))
        return 200,{"ok":True,"simulation":True,"state":"credited"}
    monkeypatch.setattr(lic,"_account_post",mock)
    monkeypatch.setattr(lic,"desktop_payment_check",lambda d:(False,"Нет подписанного разрешения."))
    ok,msg=cabinet.checkout(db,str(uuid.uuid4()))
    assert not ok and "Нет подписанного разрешения" in msg
    assert len(calls)==1 and calls[0][0]=="/api/pilot/desktop/checkout"
    monkeypatch.setattr(pilot,"LOCAL_PILOT_BUILD",False)
    with pytest.raises(ValueError): cabinet.checkout(db,str(uuid.uuid4()))
    assert len(calls)==1
