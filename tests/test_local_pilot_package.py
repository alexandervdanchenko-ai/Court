"""Local pilot: separately signed historical package, no install switch/network."""
import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from courtmon import build_config as cfg, signed_updates as signed, layout, updater
from courtmon import commercial_package as package, commercial_install as install, product_scope as scope
from tools.packaging.sign_update_manifest import sign_manifest


def pem(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def private_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    lic, signer = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    monkeypatch.setattr(cfg, 'LOCAL_PILOT_BUILD', True, raising=False)
    monkeypatch.setattr(cfg, 'COMMERCIAL_BUILD', True)
    monkeypatch.setattr(cfg, 'SERVER_PUBLIC_KEY_PEM', pem(lic))
    monkeypatch.setattr(cfg, 'UPDATE_PUBLIC_KEY_PEM', pem(signer))
    monkeypatch.setattr(cfg, 'UPDATE_MANIFEST_URL', signed.PILOT_STATIC_URL)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path/'local'))
    return lic, signer


def test_pilot_initial_install_then_historical_verify_no_switch(tmp_path, monkeypatch, pilot):
    lic, signer = pilot
    root=tmp_path/'local'/'CourtMonitor-local-pilot'
    # Product scope is tested separately by the runtime owner.
    monkeypatch.setattr(scope, 'is_own_root', lambda p: Path(p)==root)
    version, build='0.70.0',41
    vid=layout.vid_for(version,build)
    vdir=root/layout.VERSIONS/vid
    (vdir/'launcher').mkdir(parents=True)
    exe=vdir/layout.exe_name(vid)
    exe.write_bytes(b'MZ'+b'x'*1000000)
    launcher=vdir/layout.LAUNCHER_IN_VERSION
    launcher.write_bytes(b'MZ launcher')
    (root/layout.LAUNCHER_NAME).write_bytes(launcher.read_bytes())
    m=layout.make_manifest(vdir,version,build,exe.name,db_schema=10,db_min_reader=9)
    assert m['channel']==signed.PILOT_CHANNEL
    stage=root/install.HISTORY/('.setup-'+vid)
    stage.mkdir(parents=True)
    archive=stage/'package.zip'
    with ZipFile(archive,'w',ZIP_STORED) as z:
        for p in vdir.rglob('*'):
            if p.is_file(): z.write(p,vid+'/'+p.relative_to(vdir).as_posix())
    sk=tmp_path/'test-key.pem'; sk.write_bytes(private_pem(signer));sk.chmod(0o600)
    lk=tmp_path/'test-lic.pem';lk.write_bytes(pem(lic))
    raw=stage/'manifest.json'
    sign_manifest(sk,lk,signed.PILOT_STATIC_URL,exe,'https://127.0.0.1:18443/static-exe',archive,
                  'https://127.0.0.1:18443/static-package',version,build,raw)
    with pytest.raises(package.PackageError):package.verify_archive(archive,raw.read_bytes(),0)
    assert install.seed_initial(root,vid,build)==vid
    assert install.verify_active_history(root)==vid
    assert layout.read_pointer(root)==vid
    with pytest.raises(install.InstallError):install.seed_initial(root,vid,build)
    with pytest.raises(install.InstallError):install.activate(None,root,vid,build,[])
    with pytest.raises(install.InstallError):install.rollback(root,[])
    assert layout.read_pointer(root)==vid
    assert not (root/layout.PREVIOUS).exists()
    saved=root/install.HISTORY/vid/'manifest.json'
    monkeypatch.setattr(cfg,'LOCAL_PILOT_BUILD',False)
    with pytest.raises(signed.SignedUpdateError):signed.verify_manifest(saved.read_bytes(),pem(signer),signed.PILOT_STATIC_URL,0)
    # Even a valid signature with a production origin cannot transfer pilot channel.
    env=json.loads(saved.read_bytes());p=env['payload']
    for a in p['assets'].values():a['url']='https://updates.example.invalid/package'
    env['signature']=base64.b64encode(signer.sign(signed.canonical(p))).decode()
    with pytest.raises(signed.SignedUpdateError):signed.verify_manifest(json.dumps(env),pem(signer),'https://updates.example.invalid/latest.json',0)


def test_pilot_update_paths_fail_before_io(tmp_path, pilot, monkeypatch):
    import requests
    monkeypatch.setattr(requests.Session,'get',lambda *_a,**_k:pytest.fail('Unexpected outbound request'))
    for f,args in [(signed.latest,(0,)),(signed.download,({},0,True)),(signed.verify_staged,(None,0,True)),(signed.staging_dir,())]:
        with pytest.raises(signed.SignedUpdateError):f(*args)
    for f,args in [(updater.latest,()),(updater.download,({},)),(updater.install_and_restart,(None,)),(updater.launch_new,()),
                   (updater.rollback_commercial,(None,None)),(updater.commercial_previous,()),(updater.updates_dir,()),(updater.check_writable,())]:
        with pytest.raises(updater.UpdateError):f(*args)
    assert not (tmp_path/'local').exists()


def test_pilot_installer_has_distinct_identity_and_no_postinstall_run():
    src=(Path(__file__).resolve().parents[1]/'installer'/'CourtMonitor.iss').read_text(encoding='utf-8-sig')
    assert 'Danchenko.CourtMonitor.LocalPilot' in src and 'CourtMonitor-local-pilot-data' in src
    assert 'AppId={{6E5460BA-01B1-4DC4-A5AE-286CFD7A6113}}' in src
    assert '[Run]\n#ifndef LocalPilotBuild' in src and '[UninstallRun]\n#ifndef LocalPilotBuild' in src
    assert '#ifndef LocalPilotBuild\n    RetargetDesktopIcon();' in src
    assert '--verify-commercial-setup' in src
