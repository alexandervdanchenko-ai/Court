"""Synthetic precomputed snapshots only. No collector or listening server."""
from unittest.mock import patch

import pytest

from admincenter import infra_health
from console_preview import BINDING, NOW, InfraReadPrincipal, ReadGrant, create_fixture

READ = InfraReadPrincipal("infrastructure", "read", True)
GRANT = ReadGrant("infrastructure", BINDING, True, NOW+600)
PRODUCT = ReadGrant("product", BINDING, True, NOW+600)


def snapshot(age=10):
    return dict(schema=1, observed_at=NOW-age, memory_pct=37, disk_pct=0,
                services={k:"ok" for k in infra_health.COMPONENTS},
                backup=dict(state="ok", completed_at=500, restore_test_at=400),
                release=dict(state="verified", stable_version="b65217"))


def client(raw, *, grants=(GRANT,), principal=READ, clock=lambda: NOW):
    return create_fixture(grants=grants, owner=True, infra=principal,
                          health_snapshot=raw, clock=clock).test_client()


@pytest.mark.parametrize("raw", [None, {}, snapshot(-1), dict(snapshot(), memory_pct=True),
                                 dict(snapshot(), private="PRIVATE-MARKER")])
def test_unavailable(raw):
    r = client(raw).get("/fixture/")
    assert r.status_code == 200 and "Нет данных" in r.text
    assert "PRIVATE-MARKER" not in r.text and "37 %" not in r.text
    assert "Наблюдение" not in r.text and "Данные устарели" not in r.text


def test_snapshot_age_and_expiry():
    tick = [NOW]
    c = client(snapshot(300), clock=lambda:tick[0])
    with patch.object(infra_health, "collect", side_effect=AssertionError("no collection")):
        fresh = c.get("/fixture/")
        assert "Наблюдение" in fresh.text and "300 с" in fresh.text
        assert "37 %" in fresh.text and "0 %" in fresh.text
        assert "Процессор" in fresh.text and "Нет данных" in fresh.text
        assert "Работает" in fresh.text
        assert fresh.headers["Cache-Control"] == "no-store"
        tick[0] += 1
        stale = c.get("/fixture/")
        assert "Данные устарели" in stale.text and "301 с" in stale.text
        assert "37 %" not in stale.text and "Работает" not in stale.text
        tick[0] = GRANT.expires_at
        assert c.get("/fixture/").status_code == 404


@pytest.mark.parametrize("principal, grants", [
    (None, (GRANT,PRODUCT)), (READ, (PRODUCT,)),
    (InfraReadPrincipal("product","read",True), (GRANT,PRODUCT)),
    (InfraReadPrincipal("infrastructure","write",True), (GRANT,PRODUCT)),
    (InfraReadPrincipal("infrastructure","read",False), (GRANT,PRODUCT)),
    (READ, (ReadGrant("infrastructure", "other", True, NOW+1),PRODUCT))])
def test_owner_never_inherits_resources(principal, grants):
    c = client(snapshot(), principal=principal, grants=grants)
    with patch.object(infra_health, "validate_snapshot") as validate:
        r = c.get("/fixture/")
        assert r.status_code == 200 and "Платежи" in r.text
        assert 'id="infrastructure"' not in r.text and "37 %" not in r.text
        validate.assert_not_called()


def test_partial_and_unknown():
    raw = dict(snapshot(), memory_pct=None, disk_pct=None,
               services={k:"unknown" for k in infra_health.COMPONENTS},
               backup=dict(state="unknown", completed_at=None, restore_test_at=None),
               release=dict(state="unknown", stable_version=None))
    assert "Наблюдение" not in client(raw).get("/fixture/").text
    raw["services"]["database"] = "degraded"
    r = client(raw).get("/fixture/")
    assert "Наблюдение" in r.text and "Требуется внимание" in r.text
    assert "0 %" not in r.text and "Нет данных" in r.text


def test_no_wire_input_or_management():
    c = client(snapshot())
    assert c.get("/fixture/?memory_pct=11").status_code == 404
    assert c.post("/fixture/", data={"disk_pct":"1"}).status_code == 404
    assert c.get("/infra").status_code == 404
    assert c.post("/fixture/backup").status_code == 404
    assert c.get("/fixture/").text.count('<button type="button" disabled>') == 2
