"""REVIEW ONLY: bounded synthetic Linux AF_UNIX acceptance, not service code.

Execute only on a separately authorized test host/namespace with two existing
dedicated fixture UIDs and one fixture GID. No canonical database/keys.
"""
import argparse
import importlib.util
import json
import select
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time

# The exact prior contract is copied alongside this file by the reviewer.
_contract_path = Path(__file__).with_name("test_staff_unix_transport_contract.py")
_spec = importlib.util.spec_from_file_location("fixture_contract", _contract_path)
contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(contract)

PEER = struct.Struct("3i")
DEADLINE = 2.0
REQ = {"v": 1, "op": "lookup", "nonce": "1"*32, "account_ref": "a"*48}


def authorize(raw, allowed):
    if type(raw) is not bytes or len(raw) != PEER.size:
        raise PermissionError("fixture refused")
    pid, uid, gid = PEER.unpack(raw)
    if pid <= 0 or uid <= 0 or gid <= 0 or (uid, gid) != allowed:
        raise PermissionError("fixture refused")
    return pid


def wire(value):
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()
    return contract.LENGTH.pack(len(raw)) + raw


def synthetic_response():
    row = {"account_ref": "a"*48, "state": "trial",
           "trial_until": contract.NOW+1, "paid_until": None,
           "price_minor": 200000, "currency": "RUB", "period_days": 30}
    return {"v": 1, "nonce": REQ["nonce"], "checked_at": contract.NOW,
            "expires_at": contract.NOW+30, "rows": [row], "next_cursor": None}


def handle(conn, allowed):
    """One exact authenticated peer and one bounded frame; no mutation API."""
    try:
        authorize(conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, PEER.size), allowed)
    except PermissionError:
        return "peer-refused"
    try:
        req = contract.request(contract.frame(conn, contract.MAX_REQUEST,
                                              time.monotonic()+DEADLINE,
                                              time.monotonic), "support")
        if req != REQ:
            return "request-refused"
        body = wire(synthetic_response())
        if len(body)-4 > contract.MAX_RESPONSE:
            return "response-refused"
        conn.settimeout(DEADLINE)
        conn.sendall(body)
        conn.shutdown(socket.SHUT_WR)
        return "accepted"
    except (ValueError, PermissionError, TimeoutError, UnicodeError):
        return "frame-refused"


def check_slot(path, uid, gid):
    fd, before = contract.directory(path.parent, uid, gid)
    try:
        contract.directory_still(path.parent, fd, before)
        contract.bind_slot(fd, path.name)
    finally:
        os.close(fd)


def unlink_owned(path, identity):
    # No stale deletion and no recursive removal.
    if contract._identity(os.lstat(path)) != identity:
        raise RuntimeError("fixture identity changed; leave untouched")
    path.unlink()


def server(path, uid, gid, client_uid, count):
    if (os.geteuid(), os.getegid()) != (uid, gid) or uid <= 0:
        raise PermissionError("fixture identity")
    check_slot(path, uid, gid)
    # Exact fixture files only; check refusal then explicitly remove our own.
    path.symlink_to("missing-fixture")
    symlink_id = contract._identity(os.lstat(path))
    try:
        try: check_slot(path, uid, gid)
        except FileExistsError: pass
        else: raise RuntimeError("symlink admitted")
    finally: unlink_owned(path, symlink_id)
    path.write_bytes(b"fixture-only")
    regular_id = contract._identity(os.lstat(path))
    try:
        try: check_slot(path, uid, gid)
        except FileExistsError: pass
        else: raise RuntimeError("file admitted")
    finally: unlink_owned(path, regular_id)
    old = os.umask(0o117)  # 0777 & ~0117 == 0660
    identity = None
    try:
        # Bind then close without listen: actual stale fixture socket. Refuse
        # automatic stale unlink, and remove only the known inode we created.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(path))
            stale_id = contract._identity(os.lstat(path))
        try:
            try: check_slot(path, uid, gid)
            except FileExistsError: pass
            else: raise RuntimeError("stale socket admitted")
        finally: unlink_owned(path, stale_id)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(path))
            fd, before = contract.directory(path.parent, uid, gid)
            try:
                contract.directory_still(path.parent, fd, before)
                identity = contract.socket_path(fd, path.name, uid, gid)
                try:
                    contract.socket_path(fd, path.name, client_uid, gid)
                except PermissionError: pass
                else: raise RuntimeError("foreign-owner metadata admitted")
                try:
                    contract.bind_slot(fd, path.name)
                except FileExistsError:
                    pass
                else:
                    raise RuntimeError("existing socket admitted")
            finally:
                os.close(fd)
            listener.listen(1)
            listener.settimeout(8)
            print("READY", flush=True)
            result = []
            for _ in range(count):
                with listener.accept()[0] as conn:
                    result.append(handle(conn, (client_uid, gid)))
            print(json.dumps(result), flush=True)
    finally:
        os.umask(old)
        if identity is not None:
            unlink_owned(path, identity)


def client(path, server_uid, gid, scenario):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(DEADLINE)
        try:
            conn.connect(str(path))
        except PermissionError:
            if scenario != "fs-denied":
                raise
            print("fs-denied"); return
        if scenario == "fs-denied":
            raise RuntimeError("0700 traversal unexpectedly allowed")
        authorize(conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, PEER.size),
                  (server_uid, gid))
        if scenario == "peer-denied":
            # Never send any payload to a peer refused by the server.
            if conn.recv(1) != b"":
                raise RuntimeError("denied peer received data")
        elif scenario == "timeout":
            # Wait through the receiver's shorter deadline without sending.
            conn.settimeout(DEADLINE+1)
            if conn.recv(1) != b"":
                raise RuntimeError("timed-out peer received data")
        else:
            payload = {"valid": wire(REQ),
                       "oversize": contract.LENGTH.pack(contract.MAX_REQUEST+1),
                       "partial": contract.LENGTH.pack(33)+b"x",
                       "duplicate": contract._wire(b'{"v":1,"v":1}'),
                       "command": wire({"v":1,"op":"payment","nonce":"1"*32})}[scenario]
            conn.sendall(payload)
            conn.shutdown(socket.SHUT_WR)
            if scenario == "valid":
                contract.response(contract.frame(conn, contract.MAX_RESPONSE,
                                                 time.monotonic()+DEADLINE,
                                                 time.monotonic), REQ, contract.NOW)
            elif conn.recv(1) != b"":
                raise RuntimeError("malformed peer received data")
        print(scenario)


def validate_ids(server_uid, client_uid, gid):
    if any(type(x) is not int or x <= 0 for x in (server_uid, client_uid, gid)):
        raise ValueError("nonroot fixture identities required")
    if server_uid == client_uid:
        raise ValueError("distinct fixture UIDs required")
    return server_uid, client_uid, gid


def child_args(script, role, path, *args):
    return [sys.executable, "-I", "-B", str(script), role, str(path),
            *(str(x) for x in args)]


def launch(script, role, path, uid, gid, *args):
    # Only the specified child handle may be waited or reaped.
    return subprocess.Popen(child_args(script, role, path, *args),
                            user=uid, group=gid, extra_groups=[],
                            cwd=str(script.parent), env={"PATH":"/usr/bin:/bin",
                            "LANG":"C.UTF-8"}, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)


def finish(proc, limit=12):
    try:
        out, err = proc.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        proc.kill()  # only this exact Popen child handle, never search/PID guessing
        proc.communicate(timeout=3)
        raise RuntimeError("fixture child timed out")
    if proc.returncode:
        raise RuntimeError("fixture child failed")
    return out.strip()


def supervisor(server_uid, client_uid, gid, *, attested):
    validate_ids(server_uid, client_uid, gid)
    if os.geteuid() != 0 or not attested:
        raise PermissionError("requires explicit authorized fixture-only supervisor")
    # No arbitrary path input; a uniquely generated root-owned parent.
    parent = Path(tempfile.mkdtemp(prefix="courtstaff-native-", dir="/tmp"))
    parent.chmod(0o755)
    script = parent/"native_fixture.py"
    source = Path(__file__)
    # -I drops script directory from sys.path. Load the contract by exact file
    # within the root-owned copied directory rather than the environment.
    script.write_bytes(source.read_bytes())
    (parent/"test_staff_unix_transport_contract.py").write_bytes(
        Path(contract.__file__).read_bytes())
    for p in (script, parent/"test_staff_unix_transport_contract.py"):
        p.chmod(0o444)
    dirs = []
    procs = []
    result = {}
    try:
        for mode, scenarios, expected in (
            (0o700, [(client_uid,"fs-denied"), (0,"peer-denied")],
             ["peer-refused"]),
            (0o750, [(client_uid,"valid"),(server_uid,"peer-denied"),
                     (0,"peer-denied"),(client_uid,"oversize"),
                     (client_uid,"partial"),(client_uid,"duplicate"),
                     (client_uid,"command"),(client_uid,"timeout")],
             ["accepted","peer-refused","peer-refused"]+["frame-refused"]*5)):
            d = parent/("mode-%o"%mode)
            d.mkdir(mode=0o700); dirs.append(d)
            os.chown(d, server_uid, gid); d.chmod(mode)
            path = d/"read.sock"
            # Child server owns only a synthetic directory, fixture bytes and
            # no real licensing DB/group.
            p = launch(script,"server",path,server_uid,gid,server_uid,gid,
                       client_uid,len(expected)); procs.append(p)
            # Poll exact expected socket, not arbitrary process list. Bounded.
            if not select.select([p.stdout],[],[],5)[0] or p.stdout.readline().strip() != "READY":
                raise RuntimeError("fixture listener not ready")
            fd,before = contract.directory(d,server_uid,gid)
            try:
                contract.directory_still(d,fd,before)
                contract.socket_path(fd,path.name,server_uid,gid)
            finally: os.close(fd)
            for uid,scenario in scenarios:
                c = launch(script,"client",path,uid,gid,server_uid,gid,scenario)
                procs.append(c)
                if finish(c) != scenario:
                    raise RuntimeError("unexpected client result")
            output = finish(p).splitlines()
            if output != [json.dumps(expected)] or os.path.lexists(path):
                raise RuntimeError("fixture outcome or cleanup mismatch")
            result[oct(mode)] = expected
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.communicate(timeout=3)
        # Fail closed if unexpected residuals exist; leave evidence rather than
        # deleting an unproven socket/name. No recursive cleanup.
        for d in dirs:
            d.rmdir()
        script.unlink()
        (parent/"test_staff_unix_transport_contract.py").unlink()
        parent.rmdir()
    print(json.dumps({"native":True,"distinct_uid":True,"root_denied":True,
                      "results":result,"owned_children_reaped":True,
                      "fixture_sockets_absent":True,"fixture_parent_removed":True},sort_keys=True))


def main():
    if len(sys.argv)>1 and sys.argv[1] in {"server","client"}:
        role,path,*args = sys.argv[1:]
        path = Path(path)
        # Child mode is reachable only from the fixed owned fixture prefix.
        if (path.name != "read.sock" or path.parent.name not in {"mode-700","mode-750"}
                or path.parent.parent.parent != Path("/tmp")
                or not path.parent.parent.name.startswith("courtstaff-native-")):
            raise PermissionError("fixture path")
        meta = os.lstat(path.parent.parent)
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != 0 or stat.S_IMODE(meta.st_mode)!=0o755:
            raise PermissionError("fixture parent")
        if Path(__file__).resolve().parent != path.parent.parent:
            raise PermissionError("fixture script provenance")
        if role=="server": server(path,*(int(x) for x in args))
        else: client(path,int(args[0]),int(args[1]),args[2])
        return
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server-uid",type=int,required=True)
    p.add_argument("--client-uid",type=int,required=True)
    p.add_argument("--fixture-gid",type=int,required=True)
    p.add_argument("--attest-dedicated-fixture-only",action="store_true")
    a=p.parse_args()
    supervisor(a.server_uid,a.client_uid,a.fixture_gid,
               attested=a.attest_dedicated_fixture_only)


if __name__=="__main__":
    main()
