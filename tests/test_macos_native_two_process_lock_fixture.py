"""Native macOS QLockFile two-process fixture only; no application or IPC admission."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

LOCK_NAME = "synthetic.lock"
PREFIX = "cm-lock-two-process-"
IMAGE = "20261215.0602.1"
REFUSE = "--synthetic-child-refuse"
ACQUIRE = "--synthetic-child-acquire"


def require(condition):
    if not condition:
        raise ValueError("fixture refused")


def identity(st):
    return st.st_dev, st.st_ino, st.st_uid, st.st_mode


def directory_evidence(root, anchor):
    before = root.lstat()
    after = os.fstat(anchor)
    require(stat.S_ISDIR(before.st_mode) and before.st_uid == os.getuid())
    require(stat.S_IMODE(before.st_mode) == 0o700 and root.resolve(strict=True) == root)
    require(identity(before) == identity(after))
    return identity(after)


def metadata(anchor):
    entry = os.stat(LOCK_NAME, dir_fd=anchor, follow_symlinks=False)
    require(stat.S_ISREG(entry.st_mode) and entry.st_uid == os.getuid())
    require(stat.S_IMODE(entry.st_mode) == 0o600 and entry.st_nlink == 1)
    return entry.st_dev, entry.st_ino


def absent(anchor):
    try:
        os.stat(LOCK_NAME, dir_fd=anchor, follow_symlinks=False)
    except FileNotFoundError:
        return True
    return False


def runtime():
    require(sys.platform == "darwin" and os.uname().machine == "arm64")
    require(sys.version_info[:3] == (3, 12, 10))
    require(os.getuid() != 0 and os.getuid() == os.geteuid())
    require(os.environ.get("GITHUB_ACTIONS") == "true")
    require(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted")
    require(os.environ.get("ImageVersion") == IMAGE)
    require(os.environ.get("RUNNER_TEMP"))
    temp = Path(os.environ["RUNNER_TEMP"])
    require(temp.is_absolute() and not temp.is_symlink() and temp.is_dir())
    temp = temp.resolve(strict=True)
    source = Path(__file__)
    require(source.is_absolute() and source.name == "fixture.py")
    require(source.resolve(strict=True) == source and source.parent == temp.parent)
    st = source.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1)
    require(not (stat.S_IMODE(st.st_mode) & 0o022))
    import PySide6
    from PySide6.QtCore import QCoreApplication, QLockFile, qVersion
    require(PySide6.__version__ == "6.12.1" and qVersion() == "6.12.1")
    app = QCoreApplication(["SyntheticTwoProcessLockFixture"])
    require(app.applicationName())
    return temp, source, app, QLockFile


def child(role, temp, lock_class):
    # No pathname argument: only fixed parent-created cwd and inherited directory fd.
    root = Path.cwd()
    require(root.parent == temp and root.name.startswith(PREFIX))
    require(os.environ.get("CM_PARENT_PID") == str(os.getppid()) and os.getppid() > 1)
    fd_text = os.environ.get("CM_ANCHOR_FD", "")
    require(fd_text.isascii() and fd_text.isdigit() and len(fd_text) <= 4)
    anchor = int(fd_text)
    require(3 <= anchor <= 1024)
    directory_evidence(root, anchor)
    lock = lock_class(str(root / LOCK_NAME))
    lock.setStaleLockTime(0)
    try:
        if role == REFUSE:
            before = metadata(anchor)
            require(os.listdir(anchor) == [LOCK_NAME])
            require(not lock.tryLock(100) and not lock.isLocked())
            require(lock.error() == lock_class.LockError.LockFailedError)
            require(metadata(anchor) == before and os.listdir(anchor) == [LOCK_NAME])
            print("PASS synthetic child refused live parent lock")
        elif role == ACQUIRE:
            require(absent(anchor) and not os.listdir(anchor))
            require(lock.tryLock(0) and lock.isLocked())
            metadata(anchor)
            lock.unlock()
            require(not lock.isLocked() and absent(anchor) and not os.listdir(anchor))
            print("PASS synthetic child acquired and released")
        else:
            raise ValueError("unexpected fixed role")
    finally:
        if lock.isLocked():
            lock.unlock()
        os.close(anchor)


def fixed_child(role, temp, root, source, anchor):
    require(role in (REFUSE, ACQUIRE))
    directory_evidence(root, anchor)
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
           "HOME": str(root), "TMPDIR": str(root),
           "GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
           "ImageVersion": IMAGE, "RUNNER_TEMP": str(temp),
           "CM_PARENT_PID": str(os.getpid()), "CM_ANCHOR_FD": str(anchor)}
    # Exact same reviewed staged source and running interpreter; no shell, user args,
    # arbitrary executable or input. Only one directory descriptor is inherited.
    result = subprocess.run([sys.executable, "-I", "-B", str(source), role],
                            cwd=root, env=env, shell=False, close_fds=True,
                            pass_fds=(anchor,), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=10, check=False)
    expected = (b"PASS synthetic child refused live parent lock\n" if role == REFUSE
                else b"PASS synthetic child acquired and released\n")
    require(result.returncode == 0 and result.stdout == expected and not result.stderr)
    directory_evidence(root, anchor)


def parent(temp, source, lock_class):
    require("CM_PARENT_PID" not in os.environ and "CM_ANCHOR_FD" not in os.environ)
    root = Path(tempfile.mkdtemp(prefix=PREFIX, dir=temp))
    anchor = None
    lock = None
    original = root.lstat()
    try:
        require(root.parent == temp and root.name.startswith(PREFIX))
        anchor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        require(directory_evidence(root, anchor) == identity(original))
        require(absent(anchor) and not os.listdir(anchor))
        lock = lock_class(str(root / LOCK_NAME))
        lock.setStaleLockTime(0)
        require(lock.tryLock(0) and lock.isLocked())
        before = metadata(anchor)
        fixed_child(REFUSE, temp, root, source, anchor)
        require(lock.isLocked() and metadata(anchor) == before and os.listdir(anchor) == [LOCK_NAME])
        print("PASS synthetic live parent lock refused by separate process")
        lock.unlock()
        require(not lock.isLocked() and absent(anchor) and not os.listdir(anchor))
        fixed_child(ACQUIRE, temp, root, source, anchor)
        require(absent(anchor) and not os.listdir(anchor))
        print("PASS synthetic separate process acquired after parent release and cleaned")
    finally:
        if lock is not None and lock.isLocked():
            lock.unlock()
        if anchor is not None:
            try:
                require(directory_evidence(root, anchor) == identity(original))
                require(not os.listdir(anchor))
            finally:
                os.close(anchor)
        # No recursive cleanup or stale-lock removal.
        root.rmdir()


def main():
    temp, source, app, lock_class = runtime()
    previous_umask = os.umask(0o077)
    try:
        if sys.argv[1:] == []:
            parent(temp, source, lock_class)
            print("PASS native synthetic two-process lock-only fixture; actual profile, authority and startup HOLD")
        elif sys.argv[1:] == [REFUSE]:
            child(REFUSE, temp, lock_class)
        elif sys.argv[1:] == [ACQUIRE]:
            child(ACQUIRE, temp, lock_class)
        else:
            raise ValueError("unexpected fixed role")
    finally:
        os.umask(previous_umask)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("HOLD native synthetic two-process lock fixture") from None
