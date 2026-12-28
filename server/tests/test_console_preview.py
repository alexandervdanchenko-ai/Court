import re
import hashlib
import json
from itertools import product
from unittest.mock import patch

import pytest

from console_preview import (BILLING, BINDING, NOW, SAMPLE, InfraReadPrincipal,
                             ReadGrant, create_fixture, demo)

INFRA = InfraReadPrincipal("infrastructure", "read", True)
MARKERS = {"infrastructure": "Процессор", "product": "Платежи", "website": "Черновик главной"}
POST = dict(SAMPLE, action="preview")


def csrf(page):
    return re.search(r'name="csrf" value="([a-f0-9]{64})"', page.text)[1]


def grant(domain):
    return ReadGrant(domain, BINDING, True, NOW + 1)


@pytest.mark.parametrize("bits", product([False, True], repeat=3))
def test_independent_domains(bits):
    grants = tuple(grant(k) for k, bit in zip(MARKERS, bits) if bit)
    c = create_fixture(grants=grants, owner=True, infra=INFRA).test_client()
    page = c.get("/fixture/")
    assert page.status_code == (200 if any(bits) else 404)
    for bit, marker in zip(bits, MARKERS.values()):
        assert (marker in page.text) == bit
    assert (SAMPLE["title"] in page.text) == bits[2]
    assert c.post("/fixture/", data=dict(POST, csrf=csrf(page) if bits[2] else "")).status_code == (200 if bits[2] else 404)
    assert c.get("/fixture/editor.js").status_code == (200 if bits[2] else 404)
    assert page.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("args", [
    {}, dict(grants=(grant("product"),)), dict(owner=True),
    dict(grants=(grant("infrastructure"),), owner=True),
    dict(grants=(grant("infrastructure"),), infra=InfraReadPrincipal("product", "read", True)),
    dict(grants=(grant("infrastructure"),), infra=InfraReadPrincipal("infrastructure", "read", False)),
    dict(grants=(ReadGrant("website", BINDING, True, NOW),)),
    dict(grants=(ReadGrant("website", "other", True, NOW+1),)),
    dict(grants=(ReadGrant("product", BINDING, False, NOW+1),), owner=True),
    dict(grants=(grant("website"),)*2),
])
def test_closed(args):
    assert create_fixture(**args).test_client().get("/fixture/").status_code == 404


def test_exact_preview_only():
    c = demo().test_client()
    with patch("admincenter.site_content.change_request") as execute:
        page = c.get("/fixture/")
        assert page.text.count('<button type="button" disabled>') == 8
        for action in ("publish", "rollback", "backup", "release", "unknown"):
            assert c.post("/fixture/", data=dict(POST, action=action)).status_code == 400
        for extra in ({"billing_revision": BILLING}, {"title": ["abc", "def"]}, {"grants": "all"}):
            assert c.post("/fixture/", data={**POST, **extra}).status_code == 400
        for key in ("publish", "rollback", "staff", "infra", "api/account/checkout"):
            assert c.post("/"+key, data=POST).status_code == 404
        assert c.get("/fixture/?action=publish").status_code == 404
        assert c.post("/fixture/", json=POST).status_code == 415
        bad = c.post("/fixture/", data=dict(POST, title="<b>", csrf=csrf(page)))
        assert bad.status_code == 422 and "<code>" not in bad.text and "<b>" not in bad.text.split("<main")[1]
        texts = dict(SAMPLE, title="Проверка & обзор")
        response = c.post("/fixture/", data=dict(texts, action="preview", csrf=csrf(page)))
        content = dict(schema=1, texts=texts, news=[], screens={}, windows_download=None,
                       billing_revision=BILLING)
        digest = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":")).encode()).hexdigest()
        assert "<code>"+digest+"</code>" in response.text and digest not in page.text
        assert "Проверка &amp; обзор" in response.text
        execute.assert_not_called()
