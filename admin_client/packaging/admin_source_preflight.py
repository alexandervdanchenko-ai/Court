"""Read-only Admin source fixture gate. Never approves a distributable installer."""
import argparse
import ast
import hashlib
import os
from pathlib import Path
import stat

# Exact reviewed tree 9b11fa154e8537a623eedeae42fe68b626073e52.
EXPECTED = {
    "admin_client/operator.py": "076463e4c155c05dae75507a9da60cddc54f672a6458fb63345af40bd23c4f1a",
    "admin_client/staff_origin.py": "3508e4b848d1a320977c03b03565777a499b404806698e7d07016a0ee8225051",
    "admin_client/requirements.txt": "b2c7fe1d61c4e26d0de3db1359b8c6fa82e7fef634a4bb3147b0e405ac3955d3",
    "assets/fonts/Inter-Regular.ttf": "40d692fce188e4471e2b3cba937be967878f631ad3ebbbdcd587687c7ebe0c82",
    "assets/fonts/Inter-Medium.ttf": "97ad806f526e41546d46365bb3a393145f75b7b1568913db74549ad8b8dba872",
    "assets/fonts/Inter-SemiBold.ttf": "78a843fade9d4612a5567302fb595b56976eb5fcebf4fea5a5912d638bafcde3",
    "assets/fonts/Inter-OFL.txt": "262481e844521b326f5ecd053e59b98c8b2da78c8ee1bdbb6e8174305e54935a",
}
DIRS = {"admin_client", "assets", "assets/fonts"}
RELEASE_ALLOWED = False
APP_ID = "Danchenko.CourtMonitor.Admin"
INSTALL_ROOT = "CourtMonitor-admin"
EXE = "CourtMonitorAdmin.exe"
ENTRYPOINT = "admin_client.operator"
INSTALLER_ID = "{FBAB89E1-FF08-4D26-8886-6C6883BC271B}"
BLOCK = "#error Admin fixture only - release blocked"
MAX_FILE = 2 * 1024 * 1024


def _link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & 0x400)


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _read_known(path):
    before = path.lstat()
    if (_link(before) or not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1 or before.st_size > MAX_FILE):
        raise ValueError("unsafe_file")
    with path.open("rb") as f:
        opened = os.fstat(f.fileno())
        if _identity(opened) != _identity(before) or opened.st_nlink != 1:
            raise ValueError("changed_file")
        data = f.read(MAX_FILE + 1)
        if len(data) != before.st_size or _identity(os.fstat(f.fileno())) != _identity(before):
            raise ValueError("changed_file")
    if _identity(path.lstat()) != _identity(before):
        raise ValueError("changed_file")
    return data


def _disabled_operator(data):
    tree = ast.parse(data.decode("utf-8"))
    assignments = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in (
                        "APP_ID", "LIVE_STAFF_ENABLED", "LIVE_STAFF_ORIGIN"):
                    if target.id in assignments:
                        return False
                    assignments[target.id] = ast.literal_eval(node.value)
    return (assignments.get("APP_ID") == APP_ID and
            assignments.get("LIVE_STAFF_ENABLED") is False and
            assignments.get("LIVE_STAFF_ORIGIN") == "")


def verify(stage):
    """Fixed findings only; does not inspect unexpected files or copy anything.

    An exact SHA allowlist binds known source, requirements and fonts; it is
    not a secret scanner or a guarantee against a malicious concurrent writer,
    and cannot validate future frozen binaries. Release is always blocked.
    """
    seen = set()
    errors = set()
    root = Path(stage).absolute()

    def walk(directory, relative=""):
        info = directory.lstat()
        if _link(info) or not stat.S_ISDIR(info.st_mode):
            errors.add("unsafe_directory")
            return
        with os.scandir(directory) as entries:
            for entry in entries:
                rel = "/".join(filter(None, (relative, entry.name)))
                st = entry.stat(follow_symlinks=False)
                if _link(st):
                    errors.add("link_or_reparse")
                elif rel in DIRS and stat.S_ISDIR(st.st_mode):
                    walk(Path(entry.path), rel)
                elif rel in EXPECTED and stat.S_ISREG(st.st_mode):
                    if rel in seen:
                        errors.add("duplicate_entry")
                        continue
                    seen.add(rel)
                    data = _read_known(Path(entry.path))
                    if hashlib.sha256(data).hexdigest() != EXPECTED[rel]:
                        errors.add("reviewed_hash_mismatch")
                    if rel == "admin_client/operator.py":
                        if not _disabled_operator(data):
                            errors.add("operator_config_not_disconnected")
                else:
                    # No path or content of unexpected inputs is disclosed/read.
                    errors.add("unexpected_entry")

    try:
        # Reject reparse points all the way to this stage root as well.
        for parent in (*root.parents, root):
            if _link(parent.lstat()):
                return ("link_or_reparse",)
        walk(root)
    except (OSError, ValueError, UnicodeError, SyntaxError):
        errors.add("unsafe_or_unreadable_stage")
    if seen != set(EXPECTED):
        errors.add("missing_reviewed_files")
    return tuple(sorted(errors))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, type=Path)
    args = parser.parse_args(argv)
    errors = verify(args.stage)
    if errors:
        print("BLOCK: " + ", ".join(errors))
        return 1
    print("SOURCE FIXTURE VERIFIED: 7 reviewed files; RELEASE BLOCKED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
