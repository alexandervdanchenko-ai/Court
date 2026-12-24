from pathlib import Path
import unittest
from courtmon.live_board_directory import (
    INDEX_URL, directory_from_index, normalize_room, resolve_room, recognize_board_shell
)
FIXTURES=Path(__file__).parent/"fixtures"
INDEX=(FIXTURES/"msk_board_index_sample.html").read_text(encoding="utf-8")
SHELL=(FIXTURES/"msk_board_shell_sample.html").read_text(encoding="utf-8")

class BoardDirectoryTests(unittest.TestCase):
    def mapping(self,html=INDEX,source=INDEX_URL):
        return directory_from_index(html,source_url=source)
    def test_exact_published_urls_only(self):
        m=self.mapping()
        self.assertEqual(set(m),{"3037","3057"})
        self.assertIn("clientTime=2020-08-04T14%3A56%3A07",m["3037"])
        self.assertIn("clientTime=2020-08-04T14%3A58%3A06",m["3057"])
        self.assertEqual(resolve_room(INDEX,source_url=INDEX_URL,room="Зал № 3037",court_tag="MSK"),m["3037"])
    def test_other_court_or_unknown_room(self):
        for court,room in [("MSK","9999"),("MO","3037"),("msk","3037"),("MSK","3037, 3057"),("MSK","зал 3037/2")]:
            self.assertIsNone(resolve_room(INDEX,source_url=INDEX_URL,room=room,court_tag=court))
    def test_exact_source(self):
        for source in ["http://msk.arbitr.ru/node/15971",INDEX_URL+"?a=1","https://evil.example/node/15971"]:
            self.assertEqual(self.mapping(source=source),{})
    def test_bad_origin_or_path(self):
        for old,new in [("https://schedule","http://schedule"),("schedule.arbitr.ru","schedule.arbitr.ru.evil"),("schedule.arbitr.ru","evil@schedule.arbitr.ru"),("schedule.arbitr.ru","schedule.arbitr.ru:443"),("/Schedule/Operator/","/Schedule/Operator/other")]:
            self.assertEqual(self.mapping(INDEX.replace(old,new)),{})
    def test_mismatch_and_duplicate_query(self):
        for bad in [INDEX.replace("3037&amp;cabinets","9999&amp;cabinets",1),INDEX.replace("courtTag=MSK","courtTag=MO",1),INDEX.replace("courtTag=MSK","courtTag=MSK&amp;courtTag=MSK",1),INDEX.replace("courtTag=MSK","courtTag=MSK#x",1)]:
            self.assertEqual(self.mapping(bad),{})
    def test_bad_timestamp(self):
        for bad in ["2020-99-04","2020-02-31","2020-08-04%ZZ"]:
            self.assertEqual(self.mapping(INDEX.replace("2020-08-04",bad,1)),{})
    def test_duplicate_room(self):
        self.assertEqual(self.mapping(INDEX+INDEX),{})
    def test_script_markup_ignored(self):
        self.assertEqual(self.mapping("<script>"+INDEX+"</script>"),{})
    def test_oversize_or_incomplete(self):
        self.assertEqual(self.mapping("x"*1_000_001),{})
        self.assertEqual(self.mapping(INDEX+"<a href='x'>"),{})
    def test_normalize_strict(self):
        self.assertEqual(normalize_room("зал судебных заседаний № 10007"),"10007")
        for value in ["3037-3057","Зал 3037 этаж 3","3037а","０３０３７",""]:
            self.assertEqual(normalize_room(value),"")
    def test_actual_empty_shell_not_live_empty(self):
        url=self.mapping()["3037"]
        self.assertEqual(recognize_board_shell(SHELL,board_url=url,room="3037"),"unhydrated_shell")
    def test_populated_or_mismatch_unverified(self):
        url=self.mapping()["3037"]
        for html in [SHELL.replace('<span id="currentDate"></span>','<span id="currentDate">24.12.2026</span>'),SHELL.replace('<div id="sessions"></div>','<div id="sessions"><table></table></div>'),SHELL.replace('<div id="sessions"></div>','<div id="x"></div>'),SHELL+'<span id="currentTime"></span>']:
            self.assertEqual(recognize_board_shell(html,board_url=url,room="3037"),"unverified")
        self.assertEqual(recognize_board_shell(SHELL,board_url=url,room="3057"),"unverified")
    def test_no_live_queue_interface(self):
        self.assertNotIn(recognize_board_shell(SHELL,board_url=self.mapping()["3037"],room="3037"),("live","empty","zero","active"))
