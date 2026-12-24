"""MCP authorization fixtures: only fake paths/metadata and mocked extractors."""
import stat
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from courtmon import mcp_server as m, paths, personal_mcp_documents as policy

class FakeDB:
    def __init__(self, links=None):
        self.links=links or {}
    def cases(self): return [{"id":i,"folder":"","number":str(i)} for i in self.links]
    def case(self,i): return next((c for c in self.cases() if c["id"]==i),None)
    def case_folder_paths(self,i): return self.links.get(i,[])
    def get_setting(self,key,default=None): return default

class LinkedScopeTests(unittest.TestCase):
    def setUp(self):
        self.base=Path(r"C:\__CM_AUDIT_ONLY_NONEXISTENT__")
        self.cases=self.base/"Cases";self.a=self.cases/"A";self.b=self.cases/"B"
        self.doc=self.a/"ordinary.txt"; self.scanned=self.a/"scan.png"
        self.db=FakeDB({1:[str(self.a)],2:[str(self.b)]})
        self.reparse=set();self.hardlink=set();self.offline=set();self.missing=set();self.alias={}
        def lstat(path):
            if path in self.missing: raise FileNotFoundError(str(path))
            attributes=(0x400 if path in self.reparse else 0)|(0x1000 if path in self.offline else 0)
            return types.SimpleNamespace(st_mode=stat.S_IFREG if path.suffix else stat.S_IFDIR,st_size=100,st_file_attributes=attributes,st_nlink=2 if path in self.hardlink else 1)
        pairs=[patch.object(Path,"resolve",lambda path,strict=False:self.alias.get(path,path)),patch.object(Path,"lstat",lstat),
               patch.object(Path,"home",return_value=self.base/"Owner"),patch.object(paths,"cases_root",return_value=self.cases),
               patch.object(paths,"app_dir",return_value=self.base/"App"),patch.object(paths,"documents_dir",return_value=self.base/"Docs"),patch.object(m,"_log")]
        for p in pairs:p.start();self.addCleanup(p.stop)
    def call(self,fn,args,db=None):
        name=next(k for k,v in m.COURT.handlers.items() if v is fn)
        return m.handle({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}},db_factory=lambda:db or self.db)["result"]
    def test_explicit_link_and_optional_case_scope(self):
        with patch.object(m,"_text_or_index",return_value="SYNTH_ONLY") as extraction:
            self.assertFalse(self.call(m.t_read_file,{"path":str(self.doc)})["isError"])
            self.assertFalse(self.call(m.t_read_file,{"path":str(self.doc),"case_id":1})["isError"])
            self.assertTrue(self.call(m.t_read_file,{"path":str(self.doc),"case_id":2})["isError"])
            self.assertEqual(extraction.call_count,2)
    def test_unlinked_and_sensitive_paths_never_extract(self):
        with patch.object(m,"_text_or_index") as extraction:
            for path,db in ((self.cases/"Unlinked"/"ordinary.txt",self.db),(self.a/"credentials.txt",self.db),(self.a/"settings.json",self.db),(self.doc,FakeDB()),(self.base/"other.txt",FakeDB({1:[str(self.base)]}))):
                self.assertTrue(self.call(m.t_read_file,{"path":str(path)},db)["isError"])
            extraction.assert_not_called()
    def test_reparse_missing_hardlink_and_offline_cases(self):
        for field,path in ((self.reparse,self.a),(self.missing,self.doc),(self.hardlink,self.doc),(self.offline,self.doc)):
            field.add(path)
            with self.assertRaises(ValueError): policy.require(self.db,self.doc,1)
            field.clear()
        self.alias[self.doc]=self.b/"ordinary.txt"
        with self.assertRaises(ValueError):policy.require(self.db,self.doc,1)
    def test_read_document_outline_and_section_share_gate(self):
        from courtmon import docsearch
        denied=self.cases/"Unlinked"/"ordinary.txt"
        with patch.object(docsearch,"read_document") as read,patch.object(docsearch,"outline") as outline,patch.object(docsearch,"read_section") as section,patch.object(m,"_text_of") as plain:
            for fn,args in ((m.t_read_document,{"path":str(denied)}),(m.t_document_outline,{"path":str(denied)}),(m.t_read_section,{"path":str(denied),"section":"1"})):
                self.assertTrue(self.call(fn,args)["isError"])
            for f in (read,outline,section,plain):f.assert_not_called()
    def test_folder_modification_denied_other_updates_preserved(self):
        with patch.object(m,"_session") as session:
            self.assertTrue(self.call(m.t_update_case,{"case_id":1,"fields":{"folder":str(self.b)}})["isError"])
            session.assert_not_called()
            session.return_value.update_case.return_value={"ok":True}
            self.assertFalse(self.call(m.t_update_case,{"case_id":1,"fields":{"client":"SYNTH"}})["isError"])
            session.return_value.update_case.assert_called_once()
    def test_linked_scans_allowed_and_shared_exact_root(self):
        self.assertEqual(policy.require(self.db,self.scanned,1),policy._lexical(self.scanned))
        self.assertEqual(policy.require(FakeDB({1:[str(self.a)],2:[str(self.a)]}),self.doc,2),policy._lexical(self.doc))
        others=FakeDB({1:[str(self.cases)],2:[str(self.a)]})
        with self.assertRaises(ValueError):policy.require(others,self.doc,1)

if __name__ == "__main__": unittest.main()
