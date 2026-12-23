"""Проверки build-time доверенных параметров клиента без создания реального courtmon/_build.py."""
import importlib
import importlib.util
import shutil
import sys
import uuid
from pathlib import Path

import pytest

from courtmon import build_config as CONFIG
from courtmon import license as LIC

GENERATOR_PATH = Path(__file__).resolve().parents[1] / "tools" / "packaging" / "generate_build_config.py"
_spec = importlib.util.spec_from_file_location("_courtmon_build_config_generator_tests", GENERATOR_PATH)
GEN = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(GEN)


def _ed25519_public_pem():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def _load_generated(tmp_path, generated_text):
    """Загрузить checked-in resolver рядом с generated override в изолированном временном пакете."""
    name = f"courtmon_build_test_{uuid.uuid4().hex}"
    package = tmp_path / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "_build.py").write_text(generated_text, encoding="utf-8")
    shutil.copyfile(CONFIG.__file__, package / "build_config.py")
    spec = importlib.util.spec_from_file_location(
        name, package / "__init__.py", submodule_search_locations=[str(package)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        loaded = importlib.import_module(f"{name}.build_config")
        return loaded.SERVER_PUBLIC_KEY_PEM, loaded.DEFAULT_SERVER
    finally:
        for module_name in list(sys.modules):
            if module_name == name or module_name.startswith(name + "."):
                sys.modules.pop(module_name, None)


def test_checked_in_defaults_are_development_values():
    assert CONFIG.SERVER_PUBLIC_KEY_PEM == CONFIG.DEV_SERVER_PUBLIC_KEY_PEM
    assert CONFIG.DEFAULT_SERVER == ""
    assert LIC.SERVER_PUBLIC_KEY_PEM == CONFIG.DEV_SERVER_PUBLIC_KEY_PEM
    assert LIC.DEFAULT_SERVER == ""


def test_development_generator_needs_no_production_secrets(tmp_path):
    output = tmp_path / "generated.py"
    assert GEN.main(["--output", str(output)]) == 0
    namespace = {}
    exec(compile(output.read_text(encoding="utf-8"), str(output), "exec"), namespace)
    assert namespace["SERVER_PUBLIC_KEY_PEM"] == CONFIG.DEV_SERVER_PUBLIC_KEY_PEM
    assert namespace["DEFAULT_SERVER"] == ""
    assert "BUILD" not in namespace


def test_commercial_generator_writes_key_url_and_optional_build(tmp_path):
    pem = _ed25519_public_pem()
    key_file = tmp_path / "public.pem"
    key_file.write_bytes(pem)
    output = tmp_path / "generated.py"
    assert GEN.main([
        "--commercial", "--public-key", str(key_file), "--server", "https://license.example.ru/",
        "--build", "412", "--output", str(output),
    ]) == 0

    namespace = {}
    exec(compile(output.read_text(encoding="utf-8"), str(output), "exec"), namespace)
    assert namespace["SERVER_PUBLIC_KEY_PEM"] == GEN.validate_public_key(pem)
    assert namespace["DEFAULT_SERVER"] == "https://license.example.ru"
    assert namespace["BUILD"] == 412
    assert _load_generated(tmp_path / "loaded", output.read_text(encoding="utf-8")) == (
        namespace["SERVER_PUBLIC_KEY_PEM"], "https://license.example.ru")


def test_build_only_override_keeps_defaults_and_ignores_environment(tmp_path, monkeypatch):
    # Текущий CI создаёт именно такой _build.py; отсутствие license-параметров не должно ломать сборку.
    monkeypatch.setenv("SERVER_PUBLIC_KEY_PEM", _ed25519_public_pem().decode("ascii"))
    monkeypatch.setenv("COURTMON_SERVER_PUBLIC_KEY_PEM", _ed25519_public_pem().decode("ascii"))
    monkeypatch.setenv("COURTMON_LICENSE_SERVER", "https://attacker.example")
    assert _load_generated(tmp_path, "BUILD = 412\n") == (
        CONFIG.DEV_SERVER_PUBLIC_KEY_PEM, CONFIG.DEV_DEFAULT_SERVER)


def test_commercial_requires_key_server_and_non_development_key(tmp_path):
    output = tmp_path / "generated.py"
    with pytest.raises(ValueError, match="требует --public-key"):
        GEN.write_config(None, "https://license.example.ru", True, output)
    with pytest.raises(ValueError, match="требует --server"):
        GEN.write_config("public.pem", None, True, output)

    dev_key = tmp_path / "dev-public.pem"
    dev_key.write_bytes(CONFIG.DEV_SERVER_PUBLIC_KEY_PEM)
    with pytest.raises(ValueError, match="известный ключ разработки"):
        GEN.write_config(str(dev_key), "https://license.example.ru", True, output)
    assert not output.exists()


def test_public_key_must_be_valid_ed25519_pem(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    with pytest.raises(ValueError, match="не удалось прочитать"):
        GEN.validate_public_key(b"not a PEM")
    rsa_pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    with pytest.raises(ValueError, match="Ed25519"):
        GEN.validate_public_key(rsa_pem)


def test_server_url_validation_and_commercial_https():
    assert GEN.validate_server("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    assert GEN.validate_server("") == ""
    with pytest.raises(ValueError, match="HTTPS"):
        GEN.validate_server("http://license.example.ru", commercial=True)
    for value in ("license.example.ru", "ftp://license.example.ru", "https:///missing-host",
                  "https://user:password@license.example.ru", "https://license.example.ru/?x=1",
                  "https://license.example.ru/#fragment", "https://license.example.ru:bad"):
        with pytest.raises(ValueError):
            GEN.validate_server(value, commercial=True)


def test_commercial_marker_is_generated_and_missing_fields_fail_closed(tmp_path):
    pem = _ed25519_public_pem()
    public = tmp_path / "pub.pem"
    public.write_bytes(pem)
    output = tmp_path / "compiled.py"
    GEN.write_config(str(public), "https://license.example.test", True, output)
    data = {}
    exec(output.read_text(), data)
    assert data["COMMERCIAL_BUILD"] is True
    assert _load_generated(tmp_path, output.read_text()) == (data["SERVER_PUBLIC_KEY_PEM"], data["DEFAULT_SERVER"])
    with pytest.raises(RuntimeError, match="Коммерческая сборка"):
        _load_generated(tmp_path, "COMMERCIAL_BUILD = True\n")
    with pytest.raises(RuntimeError, match="Коммерческая сборка"):
        _load_generated(tmp_path, f"COMMERCIAL_BUILD = True\nSERVER_PUBLIC_KEY_PEM = {CONFIG.DEV_SERVER_PUBLIC_KEY_PEM!r}\nDEFAULT_SERVER = 'https://license.example.test'\n")


def test_separate_signed_update_key_and_url_required(tmp_path):
    lic_key = tmp_path / "license.pem"
    update_key = tmp_path / "update.pem"
    lic_key.write_bytes(_ed25519_public_pem())
    update_key.write_bytes(_ed25519_public_pem())
    output = tmp_path / "build.py"
    manifest = "https://updates.example.invalid/latest.json"
    with pytest.raises(ValueError):
        GEN.write_config(str(lic_key), "https://license.example.invalid", True, output, update_public_key=str(update_key))
    with pytest.raises(ValueError, match="отличаться"):
        GEN.write_config(str(lic_key), "https://license.example.invalid", True, output,
                         update_public_key=str(lic_key), update_manifest=manifest)
    with pytest.raises(ValueError):
        GEN.write_config(str(lic_key), "https://license.example.invalid", True, output,
                         update_public_key=str(update_key), update_manifest="http://updates.example.invalid/latest.json")
    GEN.write_config(str(lic_key), "https://license.example.invalid", True, output,
                     update_public_key=str(update_key), update_manifest=manifest)
    data = {}
    exec(output.read_text(), data)
    assert data["UPDATE_PUBLIC_KEY_PEM"] == update_key.read_bytes()
    assert data["UPDATE_MANIFEST_URL"] == manifest
    _load_generated(tmp_path, output.read_text())


def test_runtime_rejects_reused_update_key(tmp_path):
    pem = _ed25519_public_pem()
    text = GEN.render(pem, "https://license.example.invalid", commercial=True,
                      update_pem=pem, update_manifest="https://updates.example.invalid/latest.json")
    with pytest.raises(RuntimeError, match="отдельный Ed25519"):
        _load_generated(tmp_path, text)


def test_generator_console_cp1252_does_not_break_build(tmp_path):
    import os
    import subprocess
    result = subprocess.run([sys.executable, str(GENERATOR_PATH), "--output", str(tmp_path / "_build.py")],
                            env=dict(os.environ, PYTHONIOENCODING="cp1252"),
                            capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode("latin1")
    assert (tmp_path / "_build.py").is_file()


def test_personal_mobile_experiment_is_explicit_build_flag_only(tmp_path,monkeypatch):
    monkeypatch.setenv("PERSONAL_MOBILE_EXPERIMENT","1")
    assert CONFIG.PERSONAL_MOBILE_EXPERIMENT is False
    public=tmp_path/"pub-mobile.pem"
    public.write_bytes(_ed25519_public_pem())
    output=tmp_path/"build.py"
    GEN.write_config(str(public),"https://license.example.invalid",True,output)
    data={};exec(output.read_text(),data)
    assert data["PERSONAL_MOBILE_EXPERIMENT"] is False
    with pytest.raises(ValueError,match="тест личной мобильной"):
        GEN.write_config(output=output,personal_mobile_experiment=True)
    GEN.write_config(str(public),"https://license.example.invalid",True,output,personal_mobile_experiment=True)
    data={};exec(output.read_text(),data)
    assert data["PERSONAL_MOBILE_EXPERIMENT"] is True
