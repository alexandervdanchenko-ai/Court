from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from dataclasses import replace
from courtmon.live_board_directory import INDEX_URL,directory_from_index
from courtmon.live_board_active import RenderedEvidence,active_session_from_rendered,MSK

D=Path(__file__).parent/"fixtures"
INDEX=(D/"msk_board_index_sample.html").read_text(encoding="utf-8")
HTML=(D/"msk_board_active_sample.html").read_text(encoding="utf-8")
SHELL=(D/"msk_board_shell_sample.html").read_text(encoding="utf-8")
NOW=datetime(2026,12,24,11,18,40,tzinfo=MSK)
E=RenderedEvidence(NOW,"complete",False,False,1)
URL=directory_from_index(INDEX,source_url=INDEX_URL)["3037"]
KW=dict(index_html=INDEX,index_url=INDEX_URL,board_url=URL,room="3037",court_tag="MSK",evidence=E,now=NOW)

class BoardActiveTests(unittest.TestCase):
    def run_projection(self,html=HTML,**kw):
        return active_session_from_rendered(html,**{**KW,**kw})
    def test_explicit_active_only(self):
        r=self.run_projection()
        self.assertIsNotNone(r)
        self.assertEqual((r.case_number,r.scheduled_time,r.court_date,r.room),("А40-999999999/2099","10:50","2026-12-24","3037"))
        self.assertIsNone(r.pending_count)
    def test_unknown_pending_not_count(self):
        self.assertIsNone(self.run_projection().pending_count)
        self.assertIsNone(self.run_projection(HTML.replace("State:0","State:9")))
    def test_mismatch_source_room_court(self):
        for kw in [dict(board_url=None),dict(board_url=URL+"#x"),dict(index_url=INDEX_URL+"?x"),dict(room="3057"),dict(court_tag="MO")]:
            self.assertIsNone(self.run_projection(**kw))
        self.assertIsNone(self.run_projection(HTML.replace("города Москвы","города Санкт-Петербурга")))
        self.assertIsNone(self.run_projection(HTML.replace("№ 3037","№ 3057")))
    def test_freshness(self):
        for dt in [NOW-timedelta(seconds=121),NOW+timedelta(seconds=1),NOW.replace(tzinfo=None)]:
            self.assertIsNone(self.run_projection(evidence=replace(E,observed_at=dt)))
        self.assertIsNone(self.run_projection(HTML.replace("11:18","10:18",1)))
        self.assertIsNone(self.run_projection(HTML.replace("24 декабря","23 декабря")))
        self.assertIsNone(self.run_projection(now=NOW+timedelta(days=1)))
    def test_date_exact(self):
        for v in ["2026-12-23","2026-12-25","24.12.2026","2026-12-24T11:00:00","2026-99-99"]:
            self.assertIsNone(self.run_projection(HTML.replace("Date:'2026-12-24'","Date:'"+v+"'",2)))
    def test_hydration_proof(self):
        for change in [dict(ready_state="loading"),dict(loader_visible=True),dict(no_info_visible=True),dict(visible_active_count=0),dict(visible_active_count=2),dict(visible_active_count=True)]:
            self.assertIsNone(self.run_projection(evidence=replace(E,**change)))
        self.assertIsNone(self.run_projection(SHELL))
    def test_state_icon_class_joint(self):
        for bad in [HTML.replace('class="active"','class="was"'),HTML.replace('b-icon36 play','b-icon36 ok'),HTML.replace('State:1','State:0'),HTML.replace('State:0','State:1'),HTML.replace('State:1','State:2')]:
            self.assertIsNone(self.run_projection(bad))
    def test_moved_or_ambiguous(self):
        self.assertIsNone(self.run_projection(HTML.replace("MovedTo:''","MovedTo:'other'")))
        self.assertIsNone(self.run_projection(HTML.replace("State:1","State:1,State:1")))
        self.assertIsNone(self.run_projection(HTML.replace('class="active"','class="active was"')))
    def test_duplicate_active_rows(self):
        row=HTML[HTML.index('<tr class="active"'):HTML.index('</tr>',HTML.index('<tr class="active"'))+5]
        self.assertIsNone(self.run_projection(HTML.replace('</table>',row+'</table>')))
    def test_number_exact_and_time(self):
        self.assertIsNone(self.run_projection(HTML.replace("А40-999999999/2099</div>","А40-1/2099</div>")))
        self.assertIsNone(self.run_projection(HTML.replace("А40-999999999/2099","А40-999999999")))
        self.assertIsNone(self.run_projection(HTML.replace("10:50","25:50")))
    def test_no_handler_execution(self):
        self.assertIsNone(self.run_projection(HTML.replace("State:1","State:window.alert('x')")))
        self.assertIsNone(self.run_projection(HTML.replace("Date:'2026-12-24'","Date:someCall()",2)))
    def test_duplicate_header_and_table(self):
        self.assertIsNone(self.run_projection(HTML+'<span id="currentTime">11:18</span>'))
        self.assertIsNone(self.run_projection(HTML.replace('</table>','</table><table class="js-sessions_table"></table>')))
    def test_evidence_age_boundary(self):
        self.assertIsNotNone(self.run_projection(now=NOW+timedelta(seconds=120)))
        self.assertIsNone(self.run_projection(now=NOW+timedelta(seconds=121)))
