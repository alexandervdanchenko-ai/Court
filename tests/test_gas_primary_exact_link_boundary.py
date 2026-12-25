"""Current GAS boundary; synthetic HTML and recording fake registry only.

No court requests, browser, SQLite, files/credentials, or case creation.
An appeal ID, document href, displayed number or text is not an authoritative
public case-card link. Existing strict linking to an already known case is
separate and must remain unchanged.
"""
from html import escape
from types import SimpleNamespace
import pytest

from courtmon import gas
from courtmon import cabinet_links as links

CARD = "https://synthetic--district.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=4242&delo_id=1540005"
FOREIGN = "https://synthetic.invalid/card/4242"
APPEAL = "GAS-SYN-0001"
COURT = "Тестовый районный суд"
NUMBER = "2-4242/2027"


def _html(case_number=NUMBER, comment="", court_href=CARD, file_href=FOREIGN):
    case_text = f" Дело № {escape(case_number)}" if case_number else ""
    return f"""
    <table class="table-history"><tbody>
      <tr><td>1</td><td>№ {APPEAL} от 01.01.2027</td>
          <td><a href="{escape(court_href, quote=True)}">{COURT}</a> (Тестовая область){case_text}</td>
          <td>Процессуальное обращение</td><td>
            <span class="appeal-status-text">Зарегистрировано</span>
            <a href="/appeals/?process_id=synthetic-process-4242">Копия</a>
            <a href="{escape(CARD, quote=True)}">неподтверждённая карточка</a>
          </td></tr>
      <tr class="tr-expanded"><td colspan="5"><table class="status-history">
        <tr><td>01.01.2027</td><td><b>Зарегистрировано</b><i>{escape(comment)}</i></td>
            <td><a href="{escape(file_href, quote=True)}">Квитанция</a></td></tr>
      </table></td></tr>
    </tbody></table>
    """


@pytest.mark.parametrize("court_href,file_href", [
    (CARD, FOREIGN), (FOREIGN, CARD), (CARD, CARD),
])
def test_parser_never_promotes_court_anchor_or_attachment_to_case_identity(court_href, file_href):
    [appeal] = gas.parse_appeals(_html(court_href=court_href, file_href=file_href))
    assert set(appeal) == {"number","date","court","region","case_number","kind","status","process_id","history"}
    assert appeal["number"] == APPEAL and appeal["process_id"] == "synthetic-process-4242"
    assert appeal["court"] == COURT and appeal["case_number"] == NUMBER
    assert appeal["history"][0]["files"] == [{"name":"Квитанция","url":file_href,"signed":False}]
    # Existing parser knows a textual number and an appeal-specific process ID,
    # neither is the source-proven public locator nor grants new-case creation.
    assert "case_url" not in appeal and "case_id" not in appeal and "case_uid" not in appeal


def test_number_in_receipt_or_unqualified_comment_is_not_even_existing_link_evidence():
    [appeal] = gas.parse_appeals(_html(case_number="", comment=f"Указана ссылка {CARD} и номер {NUMBER}", file_href=CARD))
    assert links.gas_evidence(appeal) == (set(),"")
    assert links.gas_candidate(SimpleNamespace(), appeal) is None


class RecordingConnection:
    """Only GAS record SQL and the existing registry SELECT are admitted.

    A new registry insert/update or alternate query immediately fails; fake
    storage has no SQLite connection and cannot touch a real database.
    """
    def __init__(self):
        self.row = None
        self.registry_reads = 0
        self.writes = []
    def execute(self, sql, args=()):
        q = " ".join(sql.split())
        if q == "SELECT COUNT(*) FROM gas_appeals":
            return SimpleNamespace(fetchone=lambda: (int(self.row is not None),))
        if q == "SELECT * FROM gas_appeals WHERE number = ?":
            assert tuple(args) == (APPEAL,)
            return SimpleNamespace(fetchone=lambda: self.row)
        if q.startswith("SELECT cases.id,cases.number,cases.uid,cases.url,") and "FROM cases LEFT JOIN courts" in q:
            self.registry_reads += 1
            return SimpleNamespace(fetchall=lambda: [])
        if q.startswith("INSERT INTO gas_appeals("):
            assert self.row is None
            self.writes.append("gas_appeals:insert")
            keys=("number","reg_date","court","region","case_number","kind","status","process_id","history","case_id","first_seen","updated_at")
            self.row=dict(zip(keys,args),id=1,case_manual=0)
            return self
        if q.startswith("UPDATE gas_appeals SET status = ?"):
            assert self.row is not None and args[-1]==1
            self.writes.append("gas_appeals:update")
            keys=("status","history","case_id","court","region","case_number","kind","updated_at")
            self.row.update(zip(keys,args[:-1]))
            return self
        if q == "SELECT id FROM gas_appeals WHERE number = ?":
            assert tuple(args)==(APPEAL,)
            return SimpleNamespace(fetchone=lambda: self.row)
        if q.startswith("INSERT INTO gas_log("):
            self.writes.append("gas_log:insert")
            return self
        pytest.fail("Unexpected SQL outside isolated GAS record scope: "+q)
    def commit(self):
        pass


class EmptyRegistry:
    def __init__(self):
        self.conn=RecordingConnection()
    def get_setting(self, key, default=""):
        assert key=="gas_link_rules_v2_checked"
        return "1"
    def case(self, _):
        pytest.fail("Empty registry cannot return a case")
    def add_change(self,*_):
        pytest.fail("Unlinked appeal cannot write case history")


@pytest.mark.parametrize("case_number,comment", [
    (NUMBER,""), ("",f"Присвоен номер дела {NUMBER}"),
    ("50RS0001-01-2027-000001-11",""),
])
def test_sync_receipt_or_registered_number_remains_appeal_only_and_replay_no_new_case(case_number, comment):
    [appeal]=gas.parse_appeals(_html(case_number=case_number,comment=comment,file_href=CARD))
    db=EmptyRegistry()
    assert gas.sync(db,[appeal],download_files=False)==[]
    assert db.conn.row["case_id"] is None
    assert db.conn.row["number"]==APPEAL
    assert db.conn.registry_reads==1
    assert db.conn.writes==["gas_appeals:insert"]
    assert gas.sync(db,[appeal],download_files=False)==[]
    assert db.conn.row["case_id"] is None
    assert db.conn.writes==["gas_appeals:insert","gas_appeals:update"]
    assert db.conn.registry_reads==2


def test_existing_manual_link_not_overwritten_by_new_automatic_candidate():
    own={"id":7,"url":"https://synthetic.invalid/existing"}
    other={"id":8}
    db=SimpleNamespace(case=lambda cid:own if cid==7 else None)
    assert gas._for_existing(db,{"case_manual":1,"case_id":7},other) is own
    assert gas._for_existing(db,{"case_manual":0,"case_id":7},other) is None
