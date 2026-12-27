"""Synthetic V3 developer CLI; ephemeral test keys only, no publication."""
import ast
import hashlib

import pytest

from courtmon import signed_updates as signed
from tools.packaging import generate_build_config as gen, sign_update_manifest as tool
from test_commercial_package import make,STREAM,MANIFEST_URL
from test_v3_offline_signer import local_signer,public_of


def signer_args(private,lic,path,output):
    return ["--private-key",str(private),"--license-public-key",str(lic),
            "--manifest-url",MANIFEST_URL,"--package",str(path),
            "--version","0.70.0","--build","42","--output",str(output)]


def test_v3_cli_derives_signed_exact_artifact_url(tmp_path,local_signer):
    key,private,lic=local_signer
    path,_,_=make(tmp_path,key,package_only=True)
    output=tmp_path/"v3.json"
    args=signer_args(private,lic,path,output)
    tool.main(args+["--package-only","--v3-channel","beta","--v3-update-public-key",
        str(private.parent/"fixture-update-public.pem")])
    p=signed.verify_manifest(output.read_bytes(),public_of(key),MANIFEST_URL,41,
        expected_stream=STREAM)
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    assert p["assets"]["package"]["url"]==signed.stream_package_url(MANIFEST_URL,STREAM,42,digest)
    assert p["assets"]["package"]["sha256"]==digest


@pytest.mark.parametrize("extra",[
    ["--v3-channel","beta"],
    ["--v3-channel","beta","--package-only","--package-url","https://example.invalid/anything.zip"],
    ["--v3-channel","beta","--package-only","--exe","not-a-real-exe"],
    ["--v3-channel","beta","--package-only","--exe-url","https://example.invalid/loose.exe"],
])
def test_v3_cli_rejects_mixed_options_before_key_read(tmp_path,monkeypatch,extra):
    def forbidden(*args,**kwargs):
        pytest.fail("invalid options must not reach signer")
    monkeypatch.setattr(tool,"sign_manifest",forbidden)
    args=signer_args("missing-private","missing-license","missing-package",tmp_path/"v3.json")
    with pytest.raises(SystemExit) as exc:
        tool.main(args+extra)
    assert exc.value.code==2


def test_wrong_channel_manifest_rejected_before_key(tmp_path,monkeypatch):
    def forbidden(*args,**kwargs):
        pytest.fail("wrong channel must not reach signer")
    monkeypatch.setattr(tool,"sign_manifest",forbidden)
    args=signer_args("missing-private","missing-license","missing-package",tmp_path/"v3.json")
    with pytest.raises(SystemExit) as exc:
        tool.main(args+["--package-only","--v3-channel","stable"])
    assert exc.value.code==2


def test_legacy_cli_requires_url_but_keeps_zip_only_behavior(tmp_path,local_signer):
    key,private,lic=local_signer
    path=tmp_path/"legacy.zip"
    path.write_bytes(b"PK"+b"x"*signed.MIN_ASSET)
    output=tmp_path/"legacy.json"
    url="https://updates.example.invalid/latest.json"
    args=signer_args(private,lic,path,output)
    args[args.index("--manifest-url")+1]=url
    with pytest.raises(SystemExit):
        tool.main(args+["--package-only"])
    tool.main(args+["--package-only","--package-url","https://updates.example.invalid/42.zip"])
    assert signed.verify_manifest(output.read_bytes(),public_of(key),url,41)["format"]==signed.PACKAGE_ONLY_FORMAT


def test_compile_config_cli_v3_explicit_and_legacy_default(tmp_path,local_signer):
    key,_,lic=local_signer
    update_public=tmp_path/"update-public.pem"
    update_public.write_bytes(public_of(key))
    output=tmp_path/"generated.py"
    args=["--commercial","--public-key",str(lic),"--server","https://license.example.invalid",
        "--update-public-key",str(update_public),"--update-manifest",MANIFEST_URL,
        "--build","42","--output",str(output)]
    assert gen.main(args+["--v3-channel","beta"])==0
    tree=ast.parse(output.read_text(encoding="utf-8"))
    compiled={node.targets[0].id:ast.literal_eval(node.value) for node in tree.body
              if isinstance(node,ast.Assign)}
    assert compiled["UPDATE_EXPECTED_STREAM"]==STREAM
    assert compiled["UPDATE_MANIFEST_URL"]==MANIFEST_URL
    args[args.index("--update-manifest")+1]="https://updates.example.invalid/latest.json"
    assert gen.main(args)==0
    assert "UPDATE_EXPECTED_STREAM" not in output.read_text(encoding="utf-8")
