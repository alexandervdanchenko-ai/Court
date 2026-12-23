from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

from courtmon import form_snapshot_cli as cli


def regular(size):
    return SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_size=size,
                           st_dev=11, st_ino=42, st_file_attributes=0)


class SnapshotCliTests(unittest.TestCase):
    def test_run_sanitizes_before_write(self):
        manifest = '{"id":["sample"],"static_text":["Суд"]}'
        html = '<form id="sample"><input value="SECRET"><div>Суд</div></form>'
        paths = tuple(map(Path, ("raw.html", "review.json", "clean.html")))
        with patch.object(cli, "_read_bounded", side_effect=[manifest, html]) as read, patch.object(cli, "_write_new") as write:
            cli.run(*paths)
            self.assertEqual(read.call_args_list[0].args, (paths[1], cli.MAX_MANIFEST_BYTES))
            self.assertEqual(read.call_args_list[1].args, (paths[0], cli.MAX_HTML_BYTES))
            self.assertEqual(write.call_args.args[0], paths[2])
            self.assertNotIn(b"SECRET", write.call_args.args[1])
            self.assertIn(b'id="sample"', write.call_args.args[1])
            self.assertIn("Суд".encode(), write.call_args.args[1])

    def test_manifest_validation(self):
        for invalid in ['{"id":["x"],"id":["y"]}', '{"id":"SECRET"}', '["SECRET"]', '{"id":[2]}', 'bad-secret-json']:
            with self.assertRaises(cli.CliError) as err:
                cli._manifest(invalid)
            self.assertNotIn("SECRET", str(err.exception))

    def test_no_write_on_malformed_html(self):
        with patch.object(cli, "_read_bounded", side_effect=["{}", "<form>SECRET"]), patch.object(cli, "_write_new") as write:
            with self.assertRaises(cli.CliError) as err:
                cli.run(Path("raw.html"), Path("manifest.json"), Path("clean.html"))
            self.assertNotIn("SECRET", str(err.exception))
            write.assert_not_called()

    def test_invalid_path_before_read(self):
        for raw in ["//server/share/raw.html", r"\\server\share\raw.html", "CON.html", "file:stream.html", "raw.txt"]:
            with patch.object(cli, "_read_bounded") as read:
                with self.assertRaises(cli.CliError):
                    cli.run(Path(raw), Path("manifest.json"), Path("clean.html"))
                read.assert_not_called()

    def test_read_checks_size_before_open(self):
        with patch.object(Path, "lstat", return_value=regular(999)), patch.object(cli.os, "open") as op:
            with self.assertRaises(cli.CliError):
                cli._read_bounded(Path("raw.html"), 10)
            op.assert_not_called()

    def test_read_rejects_nonregular(self):
        for mode, attrs in [(stat.S_IFLNK, 0), (stat.S_IFIFO, 0), (stat.S_IFREG, 0x400)]:
            bad = regular(10)
            bad.st_mode, bad.st_file_attributes = mode, attrs
            with patch.object(Path, "lstat", return_value=bad), patch.object(cli.os, "open") as op:
                with self.assertRaises(cli.CliError):
                    cli._read_bounded(Path("raw.html"), 10)
                op.assert_not_called()

    def test_read_bounded_after_open_and_bom(self):
        with patch.object(Path, "lstat", return_value=regular(4)), patch.object(cli.os, "fstat", return_value=regular(4)), patch.object(cli.os, "open", return_value=99), patch.object(cli.os, "fdopen", return_value=io.BytesIO(b"\xef\xbb\xbfA")):
            self.assertEqual(cli._read_bounded(Path("raw.html"), 5), "A")
        with patch.object(Path, "lstat", return_value=regular(4)), patch.object(cli.os, "fstat", return_value=regular(4)), patch.object(cli.os, "open", return_value=99), patch.object(cli.os, "fdopen", return_value=io.BytesIO(b"123456")):
            with self.assertRaises(cli.CliError):
                cli._read_bounded(Path("raw.html"), 5)

    def test_read_identity_race(self):
        changed = regular(1)
        changed.st_ino += 1
        with patch.object(Path, "lstat", return_value=regular(1)), patch.object(cli.os, "fstat", return_value=changed), patch.object(cli.os, "open", return_value=99), patch.object(cli.os, "close") as close:
            with self.assertRaises(cli.CliError):
                cli._read_bounded(Path("raw.html"), 10)
            close.assert_called_once_with(99)

    def test_write_exclusive(self):
        with patch.object(cli.os, "open", side_effect=FileExistsError("SECRET_PATH")) as op:
            with self.assertRaises(cli.CliError) as err:
                cli._write_new(Path("existing.html"), b"clean")
            self.assertNotIn("SECRET", str(err.exception))
            self.assertTrue(op.call_args.args[1] & os.O_EXCL)
        sink = MagicMock()
        sink.__enter__.return_value = sink
        with patch.object(cli.os, "open", return_value=99), patch.object(cli.os, "fdopen", return_value=sink), patch.object(cli.os, "fsync"):
            cli._write_new(Path("new.html"), b"clean")
            sink.write.assert_called_once_with(b"clean")
            sink.flush.assert_called_once()

    def test_error_output_has_no_raw_arguments(self):
        err = io.StringIO()
        out = io.StringIO()
        with redirect_stderr(err), redirect_stdout(out):
            self.assertEqual(cli.main(["--unknown=SECRET"]), 2)
        self.assertNotIn("SECRET", err.getvalue())
        self.assertEqual("", out.getvalue())

    def test_io_errors_are_not_logged(self):
        with patch.object(Path, "lstat", side_effect=OSError("SECRET_PATH")):
            err, out = io.StringIO(), io.StringIO()
            with redirect_stderr(err), redirect_stdout(out):
                self.assertEqual(cli.main(["--input", "PRIVATE.html", "--manifest", "PRIVATE.json", "--output", "PRIVATE_CLEAN.html"]), 2)
            self.assertNotIn("PRIVATE", err.getvalue())
            self.assertNotIn("SECRET", err.getvalue())

    def test_local_files_cli_when_fs_available(self):
        try:
            workspace = tempfile.TemporaryDirectory(prefix="cm-snapshot-test-")
        except OSError:
            self.skipTest("Test environment filesystem is read-only")
        with workspace as folder:
            root = Path(folder)
            raw = root / "raw.html"
            manifest = root / "static.json"
            clean = root / "clean.html"
            raw.write_text('<form id="sample"><input value="SECRET"></form>', encoding="utf-8")
            manifest.write_text('{"id":["sample"]}', encoding="utf-8")
            args = ["--input", str(raw), "--manifest", str(manifest), "--output", str(clean)]
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(args), 0)
                original = clean.read_bytes()
                self.assertEqual(cli.main(args), 2)
            self.assertNotIn(b"SECRET", original)
            self.assertEqual(clean.read_bytes(), original)
            self.assertIn("SECRET", raw.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
