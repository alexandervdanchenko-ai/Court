"""Synthetic only: stable 211 selected read-only projection."""
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from courtmon.stable_lan_snapshot import StableSnapshotSource,SnapshotError,validate_public_case_url,validate_public_uid

class StableLanSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"synthetic.sqlite"
        c=sqlite3.connect(self.path)
        c.executescript("""CREATE TABLE courts(id INTEGER PRIMARY KEY,name TEXT);
        CREATE TABLE cases(id INTEGER PRIMARY KEY,created_at TEXT,number TEXT,court_id INTEGER,instance TEXT,next_hearing TEXT,parties TEXT,notes TEXT,url TEXT,uid TEXT);
        CREATE TABLE settings(key,value);
        INSERT INTO courts VALUES(1,'Synthetic Court');
        INSERT INTO cases VALUES(1,'2026-01-01','A-1',1,'first','2026-12-24 10:00','private-party','private-note','https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1','50RS0021-01-2025-011157-08');
        INSERT INTO cases VALUES(2,'2026-01-02','A-2',1,'appeal','2026-12-25','other-party','secret-note','https://www.ksrf.ru/Petition/CurrentStatus.php?decNumber=1&fio=private-person&oq=1','50RS0021-01-2025-011157-09');
        INSERT INTO settings VALUES('credential','never-export');
        """)
        c.commit();c.close()

    def sha(self):return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def test_explicit_scope_and_projection_no_write(self):
        before=self.sha()
        s=StableSnapshotSource(self.path)
        with self.assertRaises(SnapshotError):s.snapshot("node","upload")
        self.assertEqual(len(s.review()),2)
        s.authorize(ids=[2])
        o=s.snapshot("node","upload")
        self.assertEqual(o["cases"],[{"number":"A-2","court_name":"Synthetic Court","instance":"appeal","next_hearing":"2026-12-25"}])
        self.assertEqual(before,self.sha())
        self.assertEqual(set(self.path.parent.iterdir()),{self.path})

    def test_all_includes_new_case_and_selected_never_switches(self):
        s=StableSnapshotSource(self.path);s.review();s.authorize(ids=[1])
        c=sqlite3.connect(self.path)
        c.execute("UPDATE cases SET created_at='different' WHERE id=1");c.commit();c.close()
        with self.assertRaises(SnapshotError):s.snapshot("node","upload")
        s=StableSnapshotSource(self.path);s.review();s.authorize(all_cases=True)
        c=sqlite3.connect(self.path)
        c.execute("INSERT INTO cases VALUES(3,'2026-02-01','A-3',1,'first','','secret','','','')");c.commit();c.close()
        self.assertEqual(len(s.snapshot("node","upload")["cases"]),3)

    def test_backup_age_and_changed_backup_denied(self):
        s=StableSnapshotSource(self.path,backup=True);s.review();s.authorize(all_cases=True)
        self.assertEqual(s.snapshot("node","upload")["generated"],int(self.path.stat().st_mtime))
        c=sqlite3.connect(self.path);c.execute("UPDATE cases SET number='changed' WHERE id=1");c.commit();c.close()
        with self.assertRaises(SnapshotError):s.snapshot("node","upload")

    def test_wal_open_read_safety_and_closed_wal_refusal(self):
        c=sqlite3.connect(self.path)
        self.addCleanup(c.close)
        self.assertEqual(c.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
        c.execute("UPDATE cases SET number='A-1-wal' WHERE id=1");c.commit()
        self.assertTrue(Path(str(self.path)+"-wal").exists())
        self.assertTrue(Path(str(self.path)+"-shm").exists())
        before=self.sha()
        s=StableSnapshotSource(self.path);s.review();s.authorize(ids=[1])
        self.assertEqual(s.snapshot("node","upload")["cases"][0]["number"],"A-1-wal")
        self.assertEqual(before,self.sha())
        c.close()
        with self.assertRaises(SnapshotError):StableSnapshotSource(self.path)
        # A completed closed backup must use explicit immutable backup mode.
        b=StableSnapshotSource(self.path,backup=True);b.review();b.authorize(all_cases=True)
        self.assertEqual(len(b.snapshot("node","upload")["cases"]),2)

    def test_large_scope_not_silently_truncated(self):
        c=sqlite3.connect(self.path)
        c.executemany("INSERT INTO cases VALUES(?, '2026-04-04',?,1,'first','','secret','',?,'')",
                      [(i,f"A-{i}",f"https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id={i}") for i in range(3,1101)])
        c.commit();c.close()
        s=StableSnapshotSource(self.path);choices=s.review();s.authorize(ids=[c.id for c in choices],include_public=True)
        rows=s.snapshot("node","upload")["cases"]
        self.assertEqual(len(rows),1100)
        self.assertEqual(sum("public_url" in row for row in rows),1099)
        self.assertEqual(len({row["case_ref"] for row in rows if "case_ref" in row}),1099)


    def test_public_locator_explicit_opt_in_and_stable_ref(self):
        before=self.sha()
        s=StableSnapshotSource(self.path);review=s.review()
        self.assertTrue(all(c.public_url is None and c.uid is None for c in review))
        s.authorize(all_cases=True)
        default=s.snapshot("node","upload")
        self.assertEqual(default["v"],3)
        self.assertTrue(all(set(c)=={"number","court_name","instance","next_hearing"} for c in default["cases"]))
        s.authorize(all_cases=True,include_public=True)
        first=s.snapshot("node","upload")
        self.assertEqual(first["v"],4)
        one,two=first["cases"]
        self.assertEqual(one["public_url"],"https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1")
        self.assertEqual(one["uid"],"50RS0021-01-2025-011157-08")
        self.assertRegex(one["case_ref"],r"^[a-f0-9]{64}$")
        self.assertEqual(one["case_ref"],s.snapshot("node","upload2")["cases"][0]["case_ref"])
        self.assertNotIn("public_url",two);self.assertNotIn("uid",two);self.assertNotIn("case_ref",two)
        self.assertNotIn("private-person",str(first))
        self.assertEqual(before,self.sha())

    def test_uid_invalid_does_not_prevent_public_card(self):
        c=sqlite3.connect(self.path)
        c.execute("UPDATE cases SET uid='private-person' WHERE id=1");c.commit();c.close()
        s=StableSnapshotSource(self.path);s.review();s.authorize(ids=[1],include_public=True)
        row=s.snapshot("node","upload")["cases"][0]
        self.assertIn("public_url",row);self.assertNotIn("uid",row)

    def test_public_card_allowlist(self):
        uuid="00000000-0000-4000-8000-000000000001"
        good=[
          f"https://kad.arbitr.ru/Card/{uuid}",
          f"https://www.mos-gorsud.ru/rs/synthetic/services/cases/civil/details/{uuid}",
          f"https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/{uuid}",
          "https://www.vsrf.ru/lk/practice/claims/21-1",
          "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1&delo_id=1540006&srv_num=1",
          f"https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&_uid={uuid}&_deloId=1540005&_new=0&_hideJudge=0",
        ]
        for value in good:
            with self.subTest(value=value):self.assertEqual(validate_public_case_url(value),value)
        bad=[
          f"https://kad.arbitr.ru.evil.invalid/Card/{uuid}",
          f"https://evil.invalid/Card/{uuid}",
          f"https://user@kad.arbitr.ru/Card/{uuid}",
          f"https://kad.arbitr.ru:443/Card/{uuid}",
          f"http://kad.arbitr.ru/Card/{uuid}",
          f"https://kad.arbitr.ru/Card/{uuid}?token=private",
          f"https://kad.arbitr.ru/Card/{uuid}#private",
          f"https://www.mos-gorsud.ru/lk/services/cases/civil/details/{uuid}",
          "https://www.vsrf.ru/lk/practice/claims?keywords=private-person",
          "https://www.ksrf.ru/Petition/CurrentStatus.php?decNumber=1&fio=private-person&oq=1",
          "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=doc&case_id=1",
          "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1&token=private",
          "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1&case_id=2",
          f"https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1&_uid={uuid}",
          "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=%31",
          "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=0",
          "https://test--mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&_uid=private-name",
        ]
        for value in bad:
            with self.subTest(value=value):self.assertIsNone(validate_public_case_url(value))
        self.assertIsNone(validate_public_uid("ФИО"))
        self.assertEqual(validate_public_uid("50RS0021-01-2025-011157-08"),"50RS0021-01-2025-011157-08")

    def test_sudrf_cartoteka_numeric_and_private_host_parity(self):
        base="https://synthetic.mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=17"
        for x in ("0","1","5","2800001","2450001"):
            for key in ("new","_new"):
                u=base+"&"+key+"="+x+"&_hideJudge=1"
                self.assertEqual(validate_public_case_url(u),u)
        for u in (base+"&new=5&_new=0",base+"&new=-1",base+"&new=12345678901",
                  base+"&_hideJudge=2",base+"&captchaid=secret",base+"&case_id=18",
                  base.replace("synthetic.mo.sudrf.ru","ej.sudrf.ru"),
                  base.replace("synthetic.mo.sudrf.ru","private.ej.sudrf.ru")):
            self.assertIsNone(validate_public_case_url(u))
        self.assertEqual(validate_public_case_url(base.replace("https://synthetic.mo.sudrf.ru","HTTPS://SYNTHETIC.MO.SUDRF.RU")),base)

if __name__=="__main__":unittest.main()

