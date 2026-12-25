"""Static/mock proof only; never enters supervisor or creates sockets."""
import importlib.util
import pathlib
import struct
import unittest
from unittest.mock import patch

path=pathlib.Path(__file__).with_name("staff_unix_native_fixture.py")
spec=importlib.util.spec_from_file_location("native_fixture",path)
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
C=fixture.contract


class Fake(C.MockStream):
    def __init__(self,data,peer):
        super().__init__(data); self.peer=peer;self.sent=[];self.shutdowns=[]
    def getsockopt(self,*args): return self.peer
    def sendall(self,data): self.sent.append(data)
    def shutdown(self,arg): self.shutdowns.append(arg)


class NativeFixtureStaticTests(unittest.TestCase):
    def setUp(self):
        p=patch.object(fixture.socket,"SO_PEERCRED",17,create=True)
        p.start();self.addCleanup(p.stop)

    def test_exact_peer_and_root_refusal(self):
        self.assertEqual(fixture.authorize(struct.pack("3i",1,101,102),(101,102)),1)
        for peer in ((1,0,102),(1,103,102),(1,101,103),(0,101,102)):
            with self.assertRaises(PermissionError):
                fixture.authorize(struct.pack("3i",*peer),(101,102))

    def test_no_read_for_denied_peer(self):
        for uid in (0,103):
            stream=Fake(fixture.wire(fixture.REQ),struct.pack("3i",1,uid,102))
            self.assertEqual(fixture.handle(stream,(101,102)),"peer-refused")
            self.assertEqual(stream.requests,[]);self.assertEqual(stream.sent,[])

    def test_exact_valid_frame_only(self):
        stream=Fake(fixture.wire(fixture.REQ),struct.pack("3i",1,101,102))
        self.assertEqual(fixture.handle(stream,(101,102)),"accepted")
        self.assertEqual(stream.sent,[fixture.wire(fixture.synthetic_response())])
        C.response(fixture.synthetic_response(),fixture.REQ,C.NOW)
        self.assertEqual(set(fixture.synthetic_response()["rows"][0]),C.FIELDS)

    def test_frame_refusals(self):
        for payload in (C.LENGTH.pack(C.MAX_REQUEST+1),C.LENGTH.pack(5)+b"x",
                        C._wire(b'{"v":1,"v":1}'),
                        fixture.wire({"v":1,"op":"payment","nonce":"1"*32}),
                        TimeoutError()):
            stream=Fake(payload,struct.pack("3i",1,101,102))
            self.assertEqual(fixture.handle(stream,(101,102)),"frame-refused")
            self.assertEqual(stream.sent,[])

    def test_refuse_before_process_or_fs_without_attestation(self):
        for values in ((0,1,2),(1,1,2),(1,2,0),(True,2,3)):
            with self.assertRaises(ValueError):fixture.validate_ids(*values)
        self.assertEqual(fixture.validate_ids(1,2,3),(1,2,3))
        with patch.object(fixture.os,"geteuid",return_value=0,create=True), \
             patch.object(fixture.tempfile,"mkdtemp",side_effect=AssertionError):
            with self.assertRaises(PermissionError):
                fixture.supervisor(1,2,3,attested=False)


if __name__=="__main__":unittest.main()
