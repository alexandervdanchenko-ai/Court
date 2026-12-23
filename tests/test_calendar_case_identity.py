"""Pure exact selection routing tests for personal calendar UI adapter."""
import unittest

from courtmon.calendar_case_identity import case_identity, exact_case_id


class DB:
    def __init__(self,row):
        self.row=row
        self.lookups=[]
    def case(self,cid):
        self.lookups.append(cid)
        return self.row if self.row and self.row["id"]==cid else None


class CalendarCaseIdentityTests(unittest.TestCase):
    def setUp(self):
        self.row={"id":41,"created_at":"2027-01-03T11:00","court_id":7,
                  "number":"2-1/2027","uid":"source-id","url":"https://example.invalid/case"}
        self.identity=case_identity(self.row)

    def test_exact_row_only_and_invalid_reference_never_queries(self):
        db=DB(self.row)
        self.assertEqual(exact_case_id(db,"41",self.identity),41)
        for ref in (None,41,"","041","٤١","-41","0","99999999999999999999"):
            self.assertIsNone(exact_case_id(db,ref,self.identity))
        self.assertEqual(db.lookups,[41])

    def test_row_reuse_or_metadata_change_invalidates(self):
        for key,value in (("created_at","new"),("court_id",8),("number","different"),("uid","other"),("url","other")):
            db=DB(dict(self.row,**{key:value}))
            self.assertIsNone(exact_case_id(db,"41",self.identity))
        self.assertIsNone(exact_case_id(DB(None),"41",self.identity))
        self.assertIsNone(exact_case_id(DB(self.row),"41",None))

    def test_invalid_identity_never_guesses(self):
        for row in (None,{},dict(self.row,id=True),dict(self.row,id=0),dict(self.row,created_at="")):
            self.assertIsNone(case_identity(row))
        self.assertIsNone(exact_case_id(DB(dict(self.row,id=True)),"1",self.identity))


if __name__=="__main__":
    unittest.main()
