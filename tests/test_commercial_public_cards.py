import json
import unittest
from dataclasses import replace
from courtmon.commercial_public_cards import Review,PublicObservation,project,ProjectionError,SCHEMA,SCOPE

URL="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-0000-0000-000000000001"
KEY=(17,"2026-01-01")
ROW={"id":KEY[0],"created_at":KEY[1],"number":"33-1/2026","court_name":"Test Court","instance":"appeal",
     "next_hearing":"2026-12-24","url":URL,"notes":"PRIVATE-NOTE","parties":"PRIVATE-PARTY","password":"PRIVATE-SECRET"}
EVENT={"name":"Предварительное судебное заседание","event_date":"24.12.2026","event_time":None,"place":"Зал 4","removed":0,"missing_since":None,"result":"PRIVATE-RESULT"}
OBS=PublicObservation(URL,"33-1/2026",json.dumps({"number":"33-1/2026","tabs":["СТОРОНЫ"],"parties":[["ИСТЕЦ","Тестовый Истец"],["ОТВЕТЧИК","Тестовый Ответчик"]],"notes":"PRIVATE-NOTE"}), "ok","2026-12-23 09:00","2026-12-23 09:00",(EVENT,))
GRANT=Review(SCHEMA,SCOPE,True,(KEY,),b"a"*32)
class Tests(unittest.TestCase):
    def one(self,review=GRANT,row=ROW,obs=OBS):
        return project(review,[row],{KEY:obs})[0]
    def test_details(self):
        r=self.one()
        self.assertEqual(r["public_url"],URL)
        self.assertEqual(r["details"]["plaintiffs"],["Тестовый Истец"])
        self.assertEqual(r["details"]["defendants"],["Тестовый Ответчик"])
        self.assertEqual(r["details"]["hearing_type"],"preliminary")
        self.assertEqual(r["details"]["hearing_date"],"2026-12-24")
        self.assertIsNone(r["details"]["hearing_time"])
        self.assertEqual(r["details"]["room"],"Зал 4")
        self.assertEqual(r["next_hearing"],"2026-12-24")
        self.assertNotIn("PRIVATE-",json.dumps(r))
        self.assertNotIn("id",r); self.assertNotIn("created_at",r)
    def test_old_grant_rejected(self):
        for grant in (replace(GRANT,schema=3),replace(GRANT,scope="mobile_read"),replace(GRANT,details_opt_in=False)):
            with self.assertRaises(ProjectionError): self.one(review=grant)
    def test_explicit_selection(self):
        for grant in (replace(GRANT,selected=()),replace(GRANT,selected=((17,"other"),)),replace(GRANT,selected=(KEY,KEY))):
            with self.assertRaises(ProjectionError): self.one(review=grant)
        out=project(GRANT,[ROW,{**ROW,"id":18}],{KEY:OBS})
        self.assertEqual(len(out),1)
    def test_ref_scope(self):
        a=self.one(); b=self.one(review=replace(GRANT,ref_key=b"b"*32))
        self.assertNotEqual(a["case_ref"],b["case_ref"]);self.assertEqual(a["case_ref"],self.one()["case_ref"])
    def test_foreign_or_missing(self):
        for obs in (None,replace(OBS,source_url=URL[:-1]+"2"),replace(OBS,source_number="33-2/2026"),replace(OBS,check_status="partial"),replace(OBS,last_ok="2026-12-22 09:00"),replace(OBS,snapshot_raw='{}')):
            r=self.one(obs=obs); self.assertNotIn("public_url",r); self.assertNotIn("details",r)
    def test_unsafe_url(self):
        for bad in (URL+"?participant=NAME",URL+"?token=secret",URL.replace("https:","http:"),URL.replace("mos-gorsud.ru","evil.invalid"),URL.replace("mos-gorsud.ru","user@mos-gorsud.ru")):
            r=self.one(row={**ROW,"url":bad},obs=replace(OBS,source_url=bad));self.assertNotIn("public_url",r)
    def test_exact_time_and_ambiguity(self):
        row={**ROW,"next_hearing":"2026-12-24 00:00"}
        obs=replace(OBS,events=({**EVENT,"event_time":"00:00"},))
        self.assertEqual(self.one(row=row,obs=obs)["details"]["hearing_time"],"00:00")
        self.assertEqual(self.one(row=row)["next_hearing"],"2026-12-24")
        obs=replace(OBS,events=(EVENT,{**EVENT,"place":"Зал 7"}))
        self.assertEqual(self.one(obs=obs)["details"]["hearing_type"],"unknown")
        self.assertEqual(self.one(obs=obs)["next_hearing"],"2026-12-24")
    def test_malformed_date(self):
        r=self.one(row={**ROW,"next_hearing":"2026-02-31 00:00"})
        self.assertEqual(r["next_hearing"],"")
        self.assertIsNone(r["details"]["hearing_time"])
    def test_private_party_and_room(self):
        obs=replace(OBS,snapshot_raw=json.dumps({"number":"33-1/2026","tabs":["СТОРОНЫ"],"parties":[["ИСТЕЦ","user@example.invalid"],["ОТВЕТЧИК","Скрыто"]]}),events=({**EVENT,"place":"email@invalid"},))
        d=self.one(obs=obs)["details"]
        self.assertEqual(d["plaintiffs"],[]);self.assertEqual(d["defendants"],[]);self.assertFalse(d["participants_complete"]);self.assertEqual(d["room"],"")
if __name__=="__main__": unittest.main(verbosity=2)
