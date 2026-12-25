"""Synthetic-only tests: no root filesystem operations or network requests."""
import contextlib
import io
import os
from pathlib import Path
import stat
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy"))
# This diagnostic is deliberately Linux-only; Windows tests use explicit
# stubs only for the two Linux-specific modules never invoked in these tests.
if sys.platform == "win32":
    with patch.dict(sys.modules, {"resource": SimpleNamespace(), "termios": SimpleNamespace()}):
        import tochka_dormant_probe as tool
else:
    import tochka_dormant_probe as tool


TOKEN = b"synthetic.header.signature"


class DormantProbeTests(unittest.TestCase):
    def test_strict_token_shape(self):
        for value in (b"", b"abc", b"a.b.c\n", b"a.b.c ", b"a:b.c.d",
                      b"a.b.c\r", b"a.b.c\x00", b"a..b", b"sandbox.jwt.token",
                      b"a" * tool.MAX + b".b.c"):
            with self.subTest(value_length=len(value)):
                self.assertFalse(tool.token_ok(value))
        self.assertTrue(tool.token_ok(TOKEN))

    def test_metadata_requires_root_private_single_link(self):
        def meta(mode, uid=0, gid=0, links=1, size=1):
            return SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid,
                                   st_nlink=links, st_size=size)
        for value in (meta(stat.S_IFREG | 0o644), meta(stat.S_IFLNK | 0o600),
                      meta(stat.S_IFREG | 0o600, uid=1000),
                      meta(stat.S_IFREG | 0o600, gid=1000),
                      meta(stat.S_IFREG | 0o600, links=2),
                      meta(stat.S_IFREG | 0o600, size=0),
                      meta(stat.S_IFREG | 0o600, size=tool.MAX+1)):
            with patch.object(tool.os, "fstat", return_value=value):
                self.assertFalse(tool.safe_file(9))
        with patch.object(tool.os, "fstat", return_value=meta(stat.S_IFREG | 0o600)):
            self.assertTrue(tool.safe_file(9))
        for value in (meta(stat.S_IFDIR | 0o755), meta(stat.S_IFLNK | 0o700),
                      meta(stat.S_IFDIR | 0o700, uid=1),
                      meta(stat.S_IFDIR | 0o700, gid=1)):
            with patch.object(tool.os, "fstat", return_value=value):
                self.assertFalse(tool.safe_directory(9, 0o700))
        with patch.object(tool.os, "fstat", return_value=meta(stat.S_IFDIR | 0o700)):
            self.assertTrue(tool.safe_directory(9, 0o700))

    def test_existing_token_never_overwritten(self):
        with patch.object(tool, "read_stdin_secret", return_value=TOKEN), \
             patch.object(tool, "pinned_directory", return_value=8), \
             patch.object(tool.os, "O_NOFOLLOW", 0x20000, create=True), \
             patch.object(tool.os, "open", side_effect=FileExistsError) as op, \
             patch.object(tool.os, "unlink") as unlink, \
             patch.object(tool.os, "write") as write, \
             patch.object(tool.os, "close") as close:
            with self.assertRaises(FileExistsError):
                tool.provision()
            flags = op.call_args.args[1]
            self.assertTrue(flags & os.O_EXCL)
            self.assertTrue(flags & tool.os.O_NOFOLLOW)
            unlink.assert_not_called()
            write.assert_not_called()
            close.assert_called_once_with(8)

    def test_new_token_write_is_exact_private_and_not_echoed(self):
        output = io.StringIO()
        with patch.object(tool, "read_stdin_secret", return_value=TOKEN), \
             patch.object(tool, "pinned_directory", return_value=8), \
             patch.object(tool.os, "O_NOFOLLOW", 0x20000, create=True), \
             patch.object(tool.os, "open", return_value=9) as op, \
             patch.object(tool.os, "fchmod", create=True) as chmod, \
             patch.object(tool.os, "write", return_value=len(TOKEN)) as write, \
             patch.object(tool.os, "fsync") as sync, \
             patch.object(tool.os, "close") as close, \
             patch.object(tool, "safe_file", return_value=True), \
             contextlib.redirect_stdout(output):
            tool.provision()
        self.assertEqual(op.call_args.args[0], "token")
        self.assertEqual(op.call_args.args[2], 0o600)
        self.assertEqual(op.call_args.kwargs, {"dir_fd": 8})
        chmod.assert_called_once_with(9, 0o600)
        write.assert_called_once_with(9, TOKEN)
        self.assertEqual([x.args for x in sync.call_args_list], [(9,), (8,)])
        self.assertEqual([x.args for x in close.call_args_list], [(9,), (8,)])
        self.assertEqual(output.getvalue(), "DORMANT_TOKEN_PROVISIONED\n")

    def test_fixed_direct_verified_tls_get_only_status_and_no_body(self):
        for code in (200, 301, 401, 403, 429, 500):
            with self.subTest(status=code):
                connection = Mock()
                response = connection.getresponse.return_value
                response.status = code
                factory = Mock(return_value=connection)
                ctx = Mock()
                output = io.StringIO()
                with patch.object(tool, "read_dormant_token", return_value=TOKEN), \
                     patch.object(tool.ssl, "SSLContext", return_value=ctx) as create_ctx, \
                     contextlib.redirect_stdout(output):
                    result = tool.probe(factory)
                create_ctx.assert_called_once_with(tool.ssl.PROTOCOL_TLS_CLIENT)
                self.assertEqual(ctx.minimum_version, tool.ssl.TLSVersion.TLSv1_2)
                ctx.load_verify_locations.assert_called_once_with(
                    cafile="/etc/ssl/certs/ca-certificates.crt")
                factory.assert_called_once_with("enter.tochka.com", 443, timeout=8, context=ctx)
                connection.set_debuglevel.assert_called_once_with(0)
                connection.request.assert_called_once_with(
                    "GET", "/uapi/acquiring/v1.0/retailers",
                    headers={"Authorization": "Bearer " + TOKEN.decode(),
                             "Accept": "application/json", "Connection": "close"})
                response.read.assert_not_called()
                response.getheaders.assert_not_called()
                response.close.assert_called_once()
                connection.close.assert_called_once()
                self.assertEqual(output.getvalue(), "RETAILERS_HTTP=" + str(code) + "\n")
                self.assertEqual(result, 0 if code == 200 else 1)

    def test_tls_failure_has_no_second_attempt(self):
        ctx = Mock()
        factory = Mock()
        factory.return_value.request.side_effect = tool.ssl.SSLError("synthetic secret")
        with patch.object(tool, "read_dormant_token", return_value=TOKEN), \
             patch.object(tool.ssl, "SSLContext", return_value=ctx):
            with self.assertRaises(tool.ssl.SSLError):
                tool.probe(factory)
        factory.assert_called_once()
        factory.return_value.request.assert_called_once()
        factory.return_value.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
