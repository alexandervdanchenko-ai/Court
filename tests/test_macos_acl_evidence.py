"""Stage6: disposable ACL fixture calibration, never profile startup."""
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import unittest

from courtmon.macos_storage_evidence import observe_private_dir, StorageEvidenceError

DIRECT = {"positive_entries", "empty_or_error", "null_enoent", "query_error"}
ATTR = {"positive_entries", "explicit_zero", "explicit_noacl", "omitted", "query_error", "malformed"}


def parse_evidence(code, text):
    match = re.fullmatch(r"ACL_EVIDENCE_HOLD direct=([a-z_]+) attr=([a-z_]+)\n", text)
    if code != 4 or not match or match[1] not in DIRECT or match[2] not in ATTR:
        raise ValueError("unrecognized fixture evidence")
    return match[1], match[2]


class EvidenceParserTests(unittest.TestCase):
    def test_explicit_and_omitted_are_distinct(self):
        for state in ATTR:
            self.assertEqual(parse_evidence(4, "ACL_EVIDENCE_HOLD direct=null_enoent attr="+state+"\n"),
                             ("null_enoent",state))

    def test_no_success_status_accepted(self):
        for code in (0, 1, 2, 3, 5):
            with self.assertRaises(ValueError):
                parse_evidence(code, "ACL_EVIDENCE_HOLD direct=null_enoent attr=explicit_zero\n")

    def test_unknown_evidence_refused(self):
        for text in ("", "ACL_EVIDENCE_HOLD direct=null_enoent attr=safe\n",
                     "ACL_EVIDENCE_HOLD direct=null_enoent attr=omitted\nextra"):
            with self.assertRaises(ValueError):
                parse_evidence(4, text)


@unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "non-root fixture only")
class AnchorFixtureTests(unittest.TestCase):
    def test_path_rebound_is_not_same_descriptor(self):
        with tempfile.TemporaryDirectory(prefix="cm-stage6-anchor-") as temp:
            root = Path(temp).resolve(strict=True)
            original = root / "Anchor"
            original.mkdir(mode=0o700)
            fd = os.open(original, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                before = os.fstat(fd)
                original.rename(root / "Moved")
                original.mkdir(mode=0o700)
                replacement = original.lstat()
                self.assertNotEqual((before.st_dev,before.st_ino),(replacement.st_dev,replacement.st_ino))
                self.assertEqual((os.fstat(fd).st_dev,os.fstat(fd).st_ino),(before.st_dev,before.st_ino))
            finally:
                os.close(fd)


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64" and os.getuid() != 0,
                     "Darwin arm64 fixture required")
class NativeACLCalibration(unittest.TestCase):
    def test_fresh_entry_removed_and_explicit_empty_fixture(self):
        # No source paths or account information are printed. This writer is
        # ONLY compiled into a temporary test fixture, receives its fixture
        # child fd, and is never part of the read-only evidence helper.
        writer_src = """#include <sys/acl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdlib.h>
#include <limits.h>
int main(int argc, char **argv) {
    struct stat st;
    char *end;
    if (argc != 2) return 2;
    long fd = strtol(argv[1], &end, 10);
    if (*end || fd < 3 || fd > INT_MAX || fstat((int)fd,&st) ||
        !S_ISDIR(st.st_mode) || st.st_uid != getuid() || getuid()!=geteuid() ||
        getuid()==0 || (st.st_mode&07777)!=0700) return 2;
    acl_t empty = acl_init(0);
    if (!empty) return 3;
    int status = acl_set_fd_np((int)fd,empty,ACL_TYPE_EXTENDED);
    acl_free(empty);
    return status == 0 ? 0 : 3;
}
"""
        with tempfile.TemporaryDirectory(prefix="cm-stage6-acl-") as temp:
            root = Path(temp).resolve(strict=True)
            src = Path(__file__).resolve().with_name("macos_acl_evidence_probe.c")
            probe = root / "probe"
            writer_c = root / "fixture_writer.c"
            writer_c.write_text(writer_src,encoding="utf-8")
            writer = root / "fixture_writer"
            for source, output in ((src,probe),(writer_c,writer)):
                result = subprocess.run(["/usr/bin/clang","-Wall","-Wextra","-Werror",
                                         "-o",str(output),str(source)],capture_output=True,timeout=30)
                self.assertEqual(result.returncode,0,"fixture compiler failed")
            check = subprocess.run([str(probe),"--selftest"],capture_output=True,text=True,timeout=10)
            self.assertEqual((check.returncode,check.stdout),(0,"PARSER_SYNTHETIC_PASS\n"))
            for name in ("Fresh","Empty"):
                (root/name).mkdir(mode=0o700)
            anchor = os.open(root,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                def inspect(fd):
                    result = subprocess.run([str(probe),str(fd)],pass_fds=(fd,),
                                            capture_output=True,text=True,timeout=10)
                    return parse_evidence(result.returncode,result.stdout)
                with observe_private_dir(anchor,("Fresh",)) as fd:
                    fresh = inspect(fd)
                    self.assertNotIn("positive_entries",fresh)
                    subprocess.run(["/bin/chmod","+a","everyone allow list",str(root/"Fresh")],
                                   check=True,capture_output=True,timeout=10)
                    try:
                        present = inspect(fd)
                        self.assertEqual(present,("positive_entries","positive_entries"))
                    finally:
                        subprocess.run(["/bin/chmod","-N",str(root/"Fresh")],check=True,
                                       capture_output=True,timeout=10)
                    removed = inspect(fd)
                    self.assertNotIn("positive_entries",removed)
                with observe_private_dir(anchor,("Empty",)) as fd:
                    write = subprocess.run([str(writer),str(fd)],pass_fds=(fd,),capture_output=True,
                                           text=True,timeout=10)
                    self.assertIn(write.returncode,(0,3))
                    try:
                        empty = inspect(fd)
                        self.assertNotIn("positive_entries",empty)
                    finally:
                        subprocess.run(["/bin/chmod","-N",str(root/"Empty")],check=True,
                                       capture_output=True,timeout=10)
                print("ACL_FIXTURE fresh=%s/%s present=%s/%s removed=%s/%s explicit_empty_attempt=%s observed=%s/%s ALL_HOLD"
                      % (*fresh,*present,*removed,"applied" if write.returncode==0 else "unavailable",*empty))
            finally:
                os.close(anchor)
