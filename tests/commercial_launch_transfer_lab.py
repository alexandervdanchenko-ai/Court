"""Disposable cooperative process lab only. No product entry point or executable.

The private pipe binds an inert spawned peer, not the identity of a Windows
mapped image. SignedTarget remains synthetic evidence from the admission model.
"""
from contextlib import contextmanager
from hashlib import sha256
import multiprocessing
import os
from pathlib import Path
import secrets
import stat
from tempfile import TemporaryDirectory
from threading import Lock

import commercial_startup_admission_contract as admission
from commercial_update_journal_fixture import INTENT, PENDING

WAIT = 8


class Hold(Exception):
    pass


def require(ok):
    if ok is not True:
        raise Hold()


@contextmanager
def _exclusive(path):
    # Pre-created, never unlinked or rotated during the fixture's lifetime.
    with path.open("r+b", buffering=0) as handle:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Hold() from exc
        yield handle  # close releases ownership, including on process death


def _read(path, limit):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return admission.File(admission.State.ABSENT)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not (getattr(info, "st_file_attributes", 0) & 0x400))
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit)
    return admission.File(admission.State.ORDINARY, raw)


def _receive(pipe):
    try:
        require(pipe.poll(WAIT))
        return pipe.recv_bytes(64)
    except (EOFError, OSError) as exc:
        raise Hold() from exc


def _child(root, pipe):
    # No user code, DB, process discovery, or subprocess launch in this peer.
    with pipe:
        try:
            challenge = _receive(pipe)
            require(len(challenge) == 32)
            with _exclusive(root / "writer"):
                pipe.send_bytes(sha256(b"ready" + challenge).digest())
                require(_receive(pipe) == sha256(b"grant" + challenge).digest())
                pipe.send_bytes(b"admitted")
                require(_receive(pipe) == b"drain")
        except (Hold, EOFError, OSError):
            return


class _Attempt:
    """One retained peer per fresh ticket. Even a failed validation burns it."""
    def __init__(self, ticket, peer):
        self._lock = Lock()
        self._ticket = ticket
        self._peer = peer

    def consume(self, reply, peer, observation, snapshot, target):
        with self._lock:
            ticket, self._ticket = self._ticket, None
        require(ticket is not None and peer is self._peer and peer.is_alive())
        require(reply == sha256(b"ready" + ticket.challenge).digest())
        observed = admission.ChildObservation(
            ticket, ticket.challenge, snapshot.root, snapshot.generation,
            ticket.target, peer, True, True)
        require(admission.confirm(ticket, observation, snapshot, target, observed, self._peer))
        return sha256(b"grant" + ticket.challenge).digest()


class Lab:
    _peer = staticmethod(_child)

    def __init__(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for name in ("startup", "writer"):
            (self.root / name).write_bytes(b"0")
        (self.root / "generation").write_bytes(secrets.token_bytes(32))

    def close(self):
        self._tmp.cleanup()

    def _snapshot(self, generation):
        def read(name, limit=4096):
            return _read(self.root / name, limit)
        require(admission._absent(read(PENDING, 0)))
        require(read("generation", 32) == admission.File(admission.State.ORDINARY, generation))
        return admission.Snapshot(self.root, generation, read("lock", 0), read(INTENT, 0),
                                  read("current"), read("previous"), read("rejected", 2**20))

    @contextmanager
    def maintenance(self):
        # Contention probe only, never permission to replay or mutate metadata.
        with _exclusive(self.root / "startup"), _exclusive(self.root / "writer"):
            yield

    @contextmanager
    def launch(self, protocol, verify, hook=lambda phase: None):
        require(type(protocol) is str and protocol == "overlap/1")
        ctx = multiprocessing.get_context("spawn")
        process = None
        with _pair(ctx) as (pipe, remote):
            try:
                with _exclusive(self.root / "startup") as handle:
                    # No other starter can enter before the new child's lock.
                    with _exclusive(self.root / "writer"):
                        generation = _read(self.root / "generation", 32).raw
                        require(type(generation) is bytes and len(generation) == 32)
                        lease = admission.Lease(self.root, generation, self, handle)
                        obs = admission.LeaseObservation(lease, self, handle, True, True)
                        snap = self._snapshot(generation)
                        require(admission._target_vid(snap) is not None)
                        ticket = admission.begin(lease, obs, snap, verify(snap), secrets.token_bytes(32))
                        require(ticket is not None)
                    hook("selected")
                    process = ctx.Process(target=self._peer, args=(self.root, remote))
                    process.start()
                    remote.close()
                    attempt = _Attempt(ticket, process)
                    pipe.send_bytes(ticket.challenge)
                    reply = _receive(pipe)
                    hook("ready")
                    fresh = self._snapshot(generation)
                    target = verify(fresh)
                    require(self._snapshot(generation) == fresh)
                    grant = attempt.consume(reply, process, obs, fresh, target)
                    pipe.send_bytes(grant)
                    require(_receive(pipe) == b"admitted" and process.is_alive())
                    require(self._snapshot(generation) == fresh)
                # Parent startup lock released, child writer fence still held.
                yield process
                pipe.send_bytes(b"drain")
            finally:
                pipe.close()
                if process is not None and process.pid is not None:
                    process.join(WAIT)
                    if process.is_alive():
                        process.terminate()  # only this disposable test child
                        process.join(WAIT)
                        raise Hold()
                    status = process.exitcode
                    process.close()
                    require(status == 0)


@contextmanager
def _pair(ctx):
    parent, child = ctx.Pipe(duplex=True)
    with parent, child:
        yield parent, child
