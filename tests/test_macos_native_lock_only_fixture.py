"""Native macOS QLockFile hygiene fixture only; no application or IPC admission."""
import os
from pathlib import Path
import stat
import sys
import tempfile

LOCK_NAME = "synthetic.lock"


def require(condition):
    if not condition:
        raise ValueError("fixture refused")


def metadata(fd):
    entry = os.stat(LOCK_NAME, dir_fd=fd, follow_symlinks=False)
    require(stat.S_ISREG(entry.st_mode) and entry.st_uid == os.getuid())
    require(stat.S_IMODE(entry.st_mode) == 0o600 and entry.st_nlink == 1)
    return entry.st_dev, entry.st_ino


def absent(fd):
    try:
        os.stat(LOCK_NAME, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    return False


def fixture(lock_class, runner_temp):
    root = Path(tempfile.mkdtemp(prefix="cm-lock-fixture-", dir=runner_temp))
    anchor = None
    holders = []
    original = root.lstat()
    try:
        require(stat.S_ISDIR(original.st_mode) and original.st_uid == os.getuid())
        require(stat.S_IMODE(original.st_mode) == 0o700 and root.resolve(strict=True) == root)
        anchor = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        st = os.fstat(anchor)
        require((st.st_dev, st.st_ino, st.st_uid, st.st_mode) ==
                (original.st_dev, original.st_ino, original.st_uid, original.st_mode))
        require(not os.listdir(anchor) and absent(anchor))
        path = str(root / LOCK_NAME)
        first = lock_class(path)
        second = lock_class(path)
        holders.extend((first, second))
        for lock in holders:
            lock.setStaleLockTime(0)
        require(first.tryLock(0) and first.isLocked())
        identity = metadata(anchor)
        require(os.listdir(anchor) == [LOCK_NAME])
        # Fresh lock, same process, distinct object; no stale-removal API.
        require(not second.tryLock(100) and not second.isLocked())
        require(second.error() == lock_class.LockError.LockFailedError)
        require(first.isLocked() and metadata(anchor) == identity)
        print("PASS synthetic bounded duplicate lock refusal")
        first.unlock()
        require(not first.isLocked() and absent(anchor) and not os.listdir(anchor))
        require(second.tryLock(0) and second.isLocked())
        metadata(anchor)
        second.unlock()
        require(not second.isLocked() and absent(anchor) and not os.listdir(anchor))
        print("PASS synthetic clean release and reacquisition")
    finally:
        # Only release locks these fixture objects themselves acquired.
        for lock in reversed(holders):
            if lock.isLocked():
                lock.unlock()
        if anchor is not None:
            current = root.lstat()
            try:
                require((current.st_dev, current.st_ino, current.st_uid, current.st_mode) ==
                        (original.st_dev, original.st_ino, original.st_uid, original.st_mode))
                require(not os.listdir(anchor))
            finally:
                os.close(anchor)
        # Never recursively remove anything or remove a stale lock.
        root.rmdir()


def main():
    require(sys.platform == "darwin" and os.uname().machine == "arm64")
    require(os.getuid() != 0 and os.getuid() == os.geteuid())
    require(os.environ.get("GITHUB_ACTIONS") == "true")
    require(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted")
    require(os.environ.get("RUNNER_TEMP"))
    runner_temp = Path(os.environ["RUNNER_TEMP"])
    require(runner_temp.is_absolute() and not runner_temp.is_symlink() and runner_temp.is_dir())
    runner_temp = runner_temp.resolve(strict=True)
    import PySide6
    from PySide6.QtCore import QCoreApplication, QLockFile, qVersion
    require(PySide6.__version__ == "6.12.1" and qVersion() == "6.12.1")
    app = QCoreApplication(["SyntheticLockFixture"])
    require(app.applicationName())
    previous_umask = os.umask(0o077)
    try:
        fixture(QLockFile, runner_temp)
    finally:
        os.umask(previous_umask)
    print("PASS native synthetic lock-only fixture; actual profile, cross-process authority and startup HOLD")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("HOLD native synthetic lock fixture") from None
