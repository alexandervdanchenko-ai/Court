#!/usr/bin/env python3
"""Dormant owner-only provisioning and explicit read-only retailer probe."""
import http.client
import os
import re
import resource
import signal
import ssl
import stat
import sys
import termios

DIR = "courtlic-tochka-pending"
FILE = "token"
HOST = "enter.tochka.com"
PATH = "/uapi/acquiring/v1.0/retailers"
MAX = 16384
JWT = re.compile(rb"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\Z")


def token_ok(value):
    return (0 < len(value) <= MAX and JWT.fullmatch(value) is not None
            and value != b"sandbox.jwt.token")


def safe_directory(fd, mode=None):
    s = os.fstat(fd)
    return (stat.S_ISDIR(s.st_mode) and s.st_uid == s.st_gid == 0
            and (stat.S_IMODE(s.st_mode) == mode if mode is not None
                 else (stat.S_IMODE(s.st_mode) & 0o022) == 0))


def safe_file(fd):
    s = os.fstat(fd)
    return (stat.S_ISREG(s.st_mode) and s.st_uid == s.st_gid == 0
            and stat.S_IMODE(s.st_mode) == 0o600 and s.st_nlink == 1
            and 0 < s.st_size <= MAX)


def pinned_directory(create=False):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    etc = os.open("/etc", flags)
    try:
        if not safe_directory(etc):
            raise ValueError()
        if create:
            try:
                os.mkdir(DIR, 0o700, dir_fd=etc)
                os.fsync(etc)
            except FileExistsError:
                pass
        fd = os.open(DIR, flags, dir_fd=etc)
        if not safe_directory(fd, 0o700):
            os.close(fd)
            raise ValueError()
        return fd
    finally:
        os.close(etc)


def read_stdin_secret():
    if not sys.stdin.isatty():
        raise ValueError()
    fd = sys.stdin.fileno()
    orig = termios.tcgetattr(fd)
    changed = termios.tcgetattr(fd)
    changed[3] &= ~termios.ECHO
    try:
        termios.tcsetattr(fd, termios.TCSAFLUSH, changed)
        print("Paste rotated least-privilege JWT, then Enter:", file=sys.stderr, flush=True)
        raw = sys.stdin.buffer.readline(MAX + 2)
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, orig)
        print("", file=sys.stderr)
    if not raw.endswith(b"\n"):
        raise ValueError()
    value = raw[:-1]
    if not token_ok(value):
        raise ValueError()
    return value


def provision():
    value = read_stdin_secret()
    fd = pinned_directory(create=True)
    created = False
    try:
        out = os.open(FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                      os.O_NOFOLLOW, 0o600, dir_fd=fd)
        created = True
        try:
            os.fchmod(out, 0o600)
            offset = 0
            while offset < len(value):
                n = os.write(out, value[offset:])
                if n <= 0:
                    raise OSError()
                offset += n
            os.fsync(out)
            if not safe_file(out):
                raise ValueError()
        finally:
            os.close(out)
        os.fsync(fd)
        print("DORMANT_TOKEN_PROVISIONED")
    except BaseException:
        if created:
            os.unlink(FILE, dir_fd=fd)
            os.fsync(fd)
        raise
    finally:
        os.close(fd)


def read_dormant_token():
    fd = pinned_directory()
    try:
        token_fd = os.open(FILE, os.O_RDONLY | os.O_NONBLOCK |
                           os.O_NOFOLLOW, dir_fd=fd)
        try:
            if not safe_file(token_fd):
                raise ValueError()
            expected_size = os.fstat(token_fd).st_size
            value = os.read(token_fd, MAX + 1)
            if len(value) != expected_size or not token_ok(value):
                raise ValueError()
            return value
        finally:
            os.close(token_fd)
    finally:
        os.close(fd)


def probe(connection_factory=http.client.HTTPSConnection):
    value = read_dormant_token()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cafile="/etc/ssl/certs/ca-certificates.crt")
    # HTTPSConnection is direct: no proxy environment use or redirect following.
    connection = connection_factory(HOST, 443, timeout=8, context=context)
    try:
        connection.set_debuglevel(0)
        connection.request("GET", PATH, headers={
            "Authorization": "Bearer " + value.decode("ascii"),
            "Accept": "application/json",
            "Connection": "close",
        })
        response = connection.getresponse()
        # No body read, no response headers/merchant IDs printed, no follow-up.
        status = response.status
        response.close()
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError()
        print("RETAILERS_HTTP=" + str(status))
        return 0 if status == 200 else 1
    finally:
        connection.close()


def deadline(_signum, _frame):
    raise TimeoutError()


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ("provision", "probe"):
        print("INVALID_COMMAND")
        return 2
    if os.getuid() != 0 or os.geteuid() != 0:
        print("ROOT_REQUIRED")
        return 2
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    try:
        if sys.argv[1] == "provision":
            provision()
            return 0
        signal.signal(signal.SIGALRM, deadline)
        signal.alarm(20)
        try:
            return probe()
        finally:
            signal.alarm(0)
    except (Exception, KeyboardInterrupt):
        print("FAILED_CLOSED")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
