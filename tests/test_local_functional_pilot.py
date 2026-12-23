"""Synthetic pilot fixtures; no real URL IDs, outbound request, secret or profile."""
from contextlib import contextmanager
import json

import pytest

from tools.packaging import local_functional_pilot as P
from courtmon import license as lic, monitor as mon
from courtmon.db import Database

BASE="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/"
FIRST="10000000-0000-4000-8000-000000000001"
SECOND="10000000-0000-4000-8000-000000000002"


def selected():
    return P.cases_from_args(["33-1/2026="+BASE+FIRST,"33-2/2026="+BASE+SECOND])


def html(number="33-1/2026", court="Московский городской суд", event=True):
    movement=('<li class="tablist__tab" data-tab="events">Движение дела</li>'
              '<li class="tablist__panel" data-tab="events"><table>'
              '<thead><tr><th>Дата</th><th>Состояние</th></tr></thead>'
              '<tbody><tr><td>01.06.2026</td><td>Дело поступило</td></tr></tbody></table></li>') if event else ""
    return ('<html><body><ul class="breadcrumb"><li><a href="/mgs">'+court+'</a></li></ul>'
            '<div class="card-sud"><div class="row"><div class="left">Номер дела</div>'
            '<div class="right">'+number+'</div></div><div class="row"><div class="left">Дата регистрации</div>'
            '<div class="right">01.06.2026</div></div></div>'+movement+'</body></html>')


class Response:
    def __init__(self,url,status=200,body=b"x",headers=None):
        self.url=url; self.status_code=status; self.body=body
        self.headers=headers or {"Content-Type":"text/html; charset=utf-8"}
    def __enter__(self):return self
    def __exit__(self,*_):return False
    def iter_content(self,**_):
        yield self.body


class Transport:
    class Cookies:
        def clear(self):pass
    def __init__(self,responses):
        self.responses=iter(responses); self.calls=[]; self.cookies=self.Cookies()
        self.closed=False; self.trust_env=True
    def get(self,url,**kw):
        self.calls.append((url,kw));return next(self.responses)
    def close(self):self.closed=True


def test_pilot_only_two_distinct_canonical_detail_paths():
    a,b=selected()
    assert a.url.startswith("https://www.mos-gorsud.ru/")
    for urls in ([f"33-1/2026={BASE}{FIRST}?participant=private",f"33-2/2026={BASE}{SECOND}"],
                 [f"33-1/2026={BASE}{FIRST}",f"33-2/2026={BASE}{FIRST}"],
                 [f"33-1/2026={BASE.replace('mos-gorsud.ru','example.invalid')}{FIRST}",f"33-2/2026={BASE}{SECOND}"]):
        with pytest.raises(P.PilotError):P.cases_from_args(urls)


def test_pilot_transport_direct_exact_bounded_no_redirect_to_other_case():
    a,b=selected()
    fake=Transport([Response(a.url,302,headers={"Location":b.url})])
    with pytest.raises(P.PilotError):P.fetch_html(a,(a,b),transport=fake)
    assert len(fake.calls)==1 and fake.calls[0][1]["allow_redirects"] is False
    assert fake.calls[0][1]["verify"] is True and not fake.trust_env and fake.closed
    alias=a.url.replace("www.","")
    fake=Transport([Response(a.url,302,headers={"Location":alias}),
                    Response(alias,body=b"fixture")])
    assert P.fetch_html(a,(a,b),transport=fake)=="fixture" and len(fake.calls)==2
    fake=Transport([Response(a.url,body=b"x"*(P.MAX_BYTES+1))])
    with pytest.raises(P.PilotError):P.fetch_html(a,(a,b),transport=fake)
    assert fake.closed


def test_pilot_parser_identity_and_no_credentials():
    a,b=selected()
    card=P.parse_verified(html(),a)
    assert card.number==a.number and card.instance=="Апелляция"
    with pytest.raises(P.PilotError):P.parse_verified(html(number=b.number),a)
    with pytest.raises(P.PilotError):P.parse_verified(html(court="Другой районный суд"),a)
    with pytest.raises(P.PilotError):P.parse_verified("<html>Проверка браузера</html>",a)


def test_pilot_real_monitor_retains_last_snapshot_without_act_or_notifications(monkeypatch):
    @contextmanager
    def admitted(_db):
        yield
    # Unit test only; launcher uses real signed license and paid_operation.
    monkeypatch.setattr(lic,"paid_operation",admitted)
    monkeypatch.setattr(lic,"is_blocked",lambda _db:False)
    db=Database(":memory:")
    try:
        cases=selected();ids=P.seed(db,cases);a,b=cases
        original=mon.apply_card
        calls=[]
        def checked(*args,**kwargs):
            calls.append(kwargs)
            assert kwargs["download_acts"] is False
            return original(*args,**kwargs)
        monkeypatch.setattr(mon,"apply_card",checked)
        assert P.check_one(db,cases,a,ids[a],fetch=lambda *_:html())
        row=db.case(ids[a])
        old=row["site_snapshot"]
        events=[tuple(e) for e in db.all_events(ids[a])]
        assert old and len(events)==1
        assert P.check_one(db,cases,a,ids[a],fetch=lambda *_:html(event=False)) is False
        assert db.case(ids[a])["site_snapshot"]==old
        assert [tuple(e) for e in db.all_events(ids[a])]==events
        assert db.case(ids[a])["check_status"]==mon.CHECK_PARTIAL
        assert P.check_one(db,cases,a,ids[a],fetch=lambda *_:html(number=b.number)) is False
        assert db.case(ids[a])["site_snapshot"]==old
        assert db.case(ids[b])["site_snapshot"] is None
        assert len(calls)==1 and not db.conn.execute("SELECT 1 FROM acts").fetchall()
    finally:
        db.conn.close()
