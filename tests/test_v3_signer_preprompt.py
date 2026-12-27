"""V3 pre-prompt metadata, output and reviewed public pin tests; only synthetic fixtures."""
import os
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from tools.packaging import sign_update_manifest as tool, generate_build_config as gen
from tools.packaging import owner_update_signing as owner
from test_v3_developer_cli import signer_args
from test_v3_offline_signer import local_signer,public_of
from test_commercial_package import make,STREAM,MANIFEST_URL


@pytest.mark.parametrize("bad",["build","version","hours","notes","existing_output",
    "collision","missing_pin","malformed_pin","license_pin"])
def test_v3_bad_cli_rejected_prior_prompt_or_signer(tmp_path,local_signer,monkeypatch,bad):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    pin=private.parent/"fixture-update-public.pem"
    output=tmp_path/"v3.json"
    args=signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
        "--prompt-passphrase"]
    extra=[]
    if bad=="build":
        extra=["--build","0"]
    elif bad=="version":
        extra=["--version","00.70.0"]
    elif bad=="hours":
        extra=["--hours","169"]
    elif bad=="notes":
        extra=["--notes","x"*4097]
    elif bad=="existing_output":
        output.write_bytes(b"untouched")
    elif bad=="collision":
        args[args.index("--output")+1]=str(path)
    elif bad=="malformed_pin":
        pin.write_bytes(b"not public PEM")
    elif bad=="license_pin":
        pin=lic
    if bad!="missing_pin":
        extra+=["--v3-update-public-key",str(pin)]
    def forbidden(*args,**kwargs):
        pytest.fail("invalid inputs must not prompt or reach private signer")
    monkeypatch.setattr(owner,"owner_private_path",forbidden)
    monkeypatch.setattr(owner,"hidden_passphrase",forbidden)
    monkeypatch.setattr(tool,"sign_manifest",forbidden)
    with pytest.raises(SystemExit) as exc:
        tool.main(args+extra)
    assert exc.value.code==2
    if bad=="existing_output":
        assert output.read_bytes()==b"untouched"
    else:
        assert not output.exists()


def test_v3_valid_but_wrong_public_pin_rejects_private_key(tmp_path,local_signer):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    pin=tmp_path/"wrong-public.pem"
    pin.write_bytes(public_of(Ed25519PrivateKey.generate()))
    output=tmp_path/"v3.json"
    with pytest.raises(SystemExit):
        tool.main(signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
            "--v3-update-public-key",str(pin)])
    assert not output.exists()


def test_v3_pin_changed_during_prompt_rejected_before_private_read(tmp_path,local_signer,monkeypatch):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    pin=private.parent/"fixture-update-public.pem"
    output=tmp_path/"v3.json"
    monkeypatch.setattr(owner,"owner_private_path",lambda:private.absolute())
    def change_pin():
        pin.write_bytes(public_of(Ed25519PrivateKey.generate()))
        return None
    monkeypatch.setattr(owner,"hidden_passphrase",change_pin)
    def forbidden(*args,**kwargs):
        pytest.fail("changed public pin must not read/decrypt the private key")
    monkeypatch.setattr(serialization,"load_pem_private_key",forbidden)
    with pytest.raises(SystemExit):
        tool.main(signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
            "--v3-update-public-key",str(pin),"--prompt-passphrase"])
    assert not output.exists()


def test_v3_existing_output_appears_during_prompt_before_private_read(tmp_path,local_signer,monkeypatch):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    pin=private.parent/"fixture-update-public.pem"
    output=tmp_path/"v3.json"
    monkeypatch.setattr(owner,"owner_private_path",lambda:private.absolute())
    def create_output():
        output.write_bytes(b"untouched")
        return None
    monkeypatch.setattr(owner,"hidden_passphrase",create_output)
    def forbidden(*args,**kwargs):
        pytest.fail("existing output must not read/decrypt the private key")
    monkeypatch.setattr(serialization,"load_pem_private_key",forbidden)
    with pytest.raises(SystemExit):
        tool.main(signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
            "--v3-update-public-key",str(pin),"--prompt-passphrase"])
    assert output.read_bytes()==b"untouched"


@pytest.mark.parametrize("build",[None,0,-1,True,2**31])
def test_v3_generated_build_requires_bounded_integer(build):
    with pytest.raises(ValueError):
        gen.render(b"test-public","https://example.invalid",commercial=True,build=build,
            update_pem=b"test-update",update_manifest=MANIFEST_URL,update_expected_stream=STREAM)


@pytest.mark.parametrize("role",["owner","license","package"])
@pytest.mark.parametrize("alias_kind",["same_path","hardlink"])
def test_v3_input_alias_rejected_prior_any_content_read(tmp_path,local_signer,monkeypatch,role,alias_kind):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    pin=private.parent/"fixture-update-public.pem"
    alias=private
    if alias_kind=="hardlink":
        alias=tmp_path/"fixture-alias"
        os.link(private,alias)
        assert os.path.samefile(private,alias)
    if role=="owner":
        pin=alias
    elif role=="license":
        lic=alias
    else:
        path=alias
    def forbidden(*args,**kwargs):
        pytest.fail("aliased input must not be read, prompted or signed")
    monkeypatch.setattr(owner,"owner_private_path",forbidden)
    monkeypatch.setattr(owner,"hidden_passphrase",forbidden)
    monkeypatch.setattr(tool,"_public_pin",forbidden)
    monkeypatch.setattr(tool,"_asset",forbidden)
    monkeypatch.setattr(serialization,"load_pem_private_key",forbidden)
    output=tmp_path/"v3.json"
    with pytest.raises(SystemExit) as exc:
        tool.main(signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
            "--v3-update-public-key",str(pin),"--prompt-passphrase"])
    assert exc.value.code==2
    assert not output.exists()


def test_v3_public_inputs_must_be_distinct(tmp_path,local_signer,monkeypatch):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    output=tmp_path/"v3.json"
    def forbidden(*args,**kwargs):
        pytest.fail("aliased public inputs must not be read")
    monkeypatch.setattr(tool,"_public_pin",forbidden)
    with pytest.raises(SystemExit):
        tool.main(signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
            "--v3-update-public-key",str(lic)])
    assert not output.exists()


def test_v3_alias_introduced_during_prompt_rejected_before_private_read(tmp_path,local_signer,monkeypatch):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    pin=private.parent/"fixture-update-public.pem"
    output=tmp_path/"v3.json"
    monkeypatch.setattr(owner,"owner_private_path",lambda:private.absolute())
    def change_pin():
        pin.unlink()
        os.link(private,pin)
        return None
    monkeypatch.setattr(owner,"hidden_passphrase",change_pin)
    def forbidden(*args,**kwargs):
        pytest.fail("aliased post-prompt private key must not be read/decrypted")
    monkeypatch.setattr(serialization,"load_pem_private_key",forbidden)
    with pytest.raises(SystemExit):
        tool.main(signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
            "--v3-update-public-key",str(pin),"--prompt-passphrase"])
    assert not output.exists()


def test_v3_alias_introduced_after_hash_rejected_before_archive_preflight(tmp_path,local_signer,monkeypatch):
    from courtmon import commercial_package
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    pin=private.parent/"fixture-update-public.pem"
    output=tmp_path/"v3.json"
    original=tool._asset
    def replace_after_hash(package_path,url,signature):
        result=original(package_path,url,signature)
        path.unlink()
        os.link(private,path)
        return result
    monkeypatch.setattr(tool,"_asset",replace_after_hash)
    def forbidden(*args,**kwargs):
        pytest.fail("aliased package must not reach archive preflight")
    monkeypatch.setattr(commercial_package,"_verify_signing_archive",forbidden)
    with pytest.raises(SystemExit):
        tool.main(signer_args(private,lic,path,output)+["--package-only","--v3-channel","beta",
            "--v3-update-public-key",str(pin)])
    assert not output.exists()
