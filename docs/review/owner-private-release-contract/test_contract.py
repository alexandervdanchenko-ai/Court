import copy,unittest
from contract import *
class Tests(unittest.TestCase):
 def setUp(self):
  self.marker="cm-owner-manifest-0123456789abcdef"
  self.p=diagnostic_plan(self.marker,"a"*64)
  self.raw=encode(self.p);self.sha=digest(self.raw)
 def test_01(self):
  r=receive_diagnostic(self.raw,self.sha,self.marker)
  self.assertEqual(confirm_readback(r,self.sha,self.marker),"reviewed_scope_only_no_execution")
 def test_00_independent_pinned_dry_run(self):
  # Frozen digest reviewed independently of transport bytes.
  pinned="9174f9e1cf49e94be164b798b436f2c2a85d2ee767863c1cd8c4d0dab997ed9f"
  self.assertEqual(len(self.raw),421)
  self.assertEqual(digest(self.raw),pinned)
  receipt=receive_diagnostic(self.raw,pinned,self.marker)
  self.assertEqual(receipt,{"state":"validated_not_executed","sha256":pinned,"marker":"cm-owner-manifest-0123456789abcdef","route_count":1})
  self.assertEqual(confirm_readback(receipt,pinned,self.marker),"reviewed_scope_only_no_execution")
 def test_02_stale_digest(self):
  old=encode(diagnostic_plan("cm-owner-manifest-0000000000000000","a"*64))
  with self.assertRaises(ValueError):receive_diagnostic(old,self.sha,self.marker)
 def test_03_stale_even_own_digest(self):
  old=encode(diagnostic_plan("cm-owner-manifest-0000000000000000","a"*64))
  with self.assertRaises(ValueError):receive_diagnostic(old,digest(old),self.marker)
 def test_04_route_broadening(self):
  for key,val in (("other_routes",True),("stable_promotion",True),("acl","public"),("route",PREFIX+"/installers/evil.exe"),("methods",["GET","POST"]),("rollback_required",False)):
   with self.subTest(key=key):
    p=dict(self.p);p[key]=val;d=encode(p)
    with self.assertRaises(ValueError):receive_diagnostic(d,digest(d),self.marker)
 def test_05_duplicate(self):
  d=self.raw[:-1]+b',"schema":1}'
  with self.assertRaises(ValueError):receive_diagnostic(d,digest(d),self.marker)
 def test_06_noncanonical(self):
  d=b" "+self.raw
  with self.assertRaises(ValueError):receive_diagnostic(d,digest(d),self.marker)
 def test_07_receipt_mismatch(self):
  r=receive_diagnostic(self.raw,self.sha,self.marker);r["route_count"]=3
  with self.assertRaises(ValueError):confirm_readback(r,self.sha,self.marker)
 def test_08_wrong_digest(self):
  with self.assertRaises(ValueError):receive_diagnostic(self.raw,"b"*64,self.marker)
 def release(self,build=65001):
  payload={"format":"courtmon-update/2","channel":"commercial-windows-x64","build":build,"assets":{"package":{"url":f"https://courtmonitor.ru/commercial/windows-x64/packages/b{build}/CourtMonitor-commercial-win64.zip","size":12,"sha256":"d"*64}}}
  envelope=encode({"payload":payload,"signature":"SYNTHETIC_NOT_VALID"})
  e={"build":build,"sha256":"e"*64,"size":13,"source_tree_sha256":"f"*64,"approval_scope":"owner_private_only"}
  return payload,envelope,e
 def test_09_release(self):
  p,m,e=self.release();r=release_routes(65001,p,digest(m),m,"d"*64,12,e)
  self.assertFalse(r["activate"]);self.assertEqual(r["acl"],"owner_private_only")
  self.assertTrue(all(v.startswith("releases/b65001/") for v in r["routes"].values()))
  self.assertIn(LATEST_EXE,r["routes"])
 def test_10_old_installer(self):
  p,m,e=self.release();e["build"]=65000
  with self.assertRaises(ValueError):release_routes(65001,p,digest(m),m,"d"*64,12,e)
 def test_11_wrong_package(self):
  p,m,e=self.release()
  with self.assertRaises(ValueError):release_routes(65001,p,digest(m),m,"c"*64,12,e)
 def test_12_public_scope(self):
  p,m,e=self.release();e["approval_scope"]="public"
  with self.assertRaises(ValueError):release_routes(65001,p,digest(m),m,"d"*64,12,e)
 def test_13_wrong_manifest(self):
  p,m,e=self.release()
  with self.assertRaises(ValueError):release_routes(65001,p,"a"*64,m,"d"*64,12,e)
 def test_14b_noncanonical_manifest_envelope(self):
  p,m,e=self.release();m=b"  "+m+b"\n"
  r=release_routes(65001,p,digest(m),m,"d"*64,12,e)
  self.assertFalse(r["activate"])
 def test_14_manifest_payload_mismatch(self):
  p,m,e=self.release();p["build"]=65002
  with self.assertRaises(ValueError):release_routes(65001,p,digest(m),m,"d"*64,12,e)
if __name__=="__main__":unittest.main(verbosity=2)

