from pathlib import Path
import importlib.util
import shutil

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("check_secrets",ROOT/"tools/packaging/check_secrets.py")
scan=importlib.util.module_from_spec(spec);spec.loader.exec_module(scan)


def test_token_crossing_chunk_boundary_is_blocked(tmp_path,monkeypatch,capsys):
    monkeypatch.setattr(scan,"BLOCK",64)
    token=b"ghp_"+b"A"*36
    f=tmp_path/"generated.py"
    f.write_bytes(b" "*60+token)
    assert scan.check(tmp_path,[f],True)==1
    output=capsys.readouterr().out.encode()
    assert token not in output and b"GitHub token" in output


def test_known_dev_key_source_only(tmp_path):
    source=ROOT/scan.DEV_KEY_PATH
    copied=tmp_path/"artifact.pem"
    shutil.copyfile(source,copied)
    assert not scan.inspect(source,scan.DEV_KEY_PATH,source=True)
    assert "private PEM" in scan.inspect(copied,scan.DEV_KEY_PATH,source=False)
    copied.write_bytes(copied.read_bytes()+b"\n")
    assert "private PEM" in scan.inspect(copied,scan.DEV_KEY_PATH,source=True)


def test_fixture_exception_not_applied_to_artifacts():
    p=ROOT/"tests/test_actionlog.py"
    assert not scan.inspect(p,"tests/test_actionlog.py",source=True)
    assert "Telegram token" in scan.inspect(p,"tests/test_actionlog.py",source=False)
