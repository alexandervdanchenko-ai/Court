"""Dormant local MCP admission contract, exercised only with synthetic SQLite.

No production caller, path, process inspection, host termination or IPC. The
future Windows adapter must prove exact profile/user, GUI generation, peer
instance and complete native inventory *before* using this contract. Synthetic
evidence objects are not authentication and may never be constructed from
untrusted JSON or PID-only observations. Every operation must acquire a ticket
before queueing; release only after owned DB/files/network/response cleanup.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import re
import sqlite3

_PROTOCOL = "personal-mcp-exit-fixture/2"
_SCHEMA = (
    "CREATE TABLE mcp_gate(id INTEGER PRIMARY KEY CHECK(id=1), protocol TEXT NOT NULL, "
    "scope TEXT NOT NULL, generation TEXT NOT NULL, epoch INTEGER NOT NULL CHECK(epoch>=0), "
    "mode TEXT NOT NULL CHECK(mode IN ('open','paused','sealed')))",
    "CREATE TABLE mcp_peers(instance TEXT PRIMARY KEY NOT NULL, role TEXT NOT NULL "
    "CHECK(role IN ('court','consultant','flash')), pid INTEGER NOT NULL CHECK(pid>0), "
    "birth INTEGER NOT NULL CHECK(birth>0), ack INTEGER, UNIQUE(pid)) WITHOUT ROWID",
    "CREATE TABLE mcp_tickets(instance TEXT NOT NULL REFERENCES mcp_peers(instance), "
    "operation TEXT NOT NULL, PRIMARY KEY(instance,operation)) WITHOUT ROWID",
    "CREATE TABLE mcp_completed(instance TEXT NOT NULL REFERENCES mcp_peers(instance), "
    "operation TEXT NOT NULL, PRIMARY KEY(instance,operation)) WITHOUT ROWID",
)
_NAMES = ("mcp_gate","mcp_peers","mcp_tickets","mcp_completed")
# Synthetic fixture limits, not production capacity or retention decisions.
_MAX_PEERS = 64
_MAX_OPERATIONS = 4096


class GateError(RuntimeError):
    """Refuse a transition; do not infer quiescence from an error."""


def _hex(value, size):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{"+str(size)+r"}",value) is not None


@dataclass(frozen=True)
class PeerEvidence:
    scope: str
    generation: str
    instance: str
    role: str
    pid: int
    birth: int

    def valid(self):
        return (_hex(self.scope,64) and _hex(self.generation,32) and _hex(self.instance,32)
                and self.role in ("court","consultant","flash")
                and type(self.pid) is int and 0<self.pid<=2**32-1
                and type(self.birth) is int and 0<self.birth<=2**63-1)


@dataclass(frozen=True)
class Pause:
    scope: str
    generation: str
    epoch: int


@dataclass(frozen=True)
class InventoryEvidence:
    """Trusted fixture inventory bound to one exact persisted pause epoch.

    A future native adapter must independently prove completeness; this value
    is not authentication or proof merely because it was constructed.
    """
    peers: tuple[PeerEvidence,...]
    complete: bool
    pause: Pause


@dataclass(frozen=True)
class CleanupEvidence:
    """Exact peer + one operation OR current pause; no remaining owned resource.

    The caller is a trusted injected fixture adapter. A future native adapter
    must observe all owned resources, not infer cleanup from a Boolean.
    """
    peer: PeerEvidence
    operation: str | None
    pause: Pause | None
    complete: bool
    remaining: tuple

    def matches(self, peer, *, operation=None, pause=None):
        return (type(self.peer) is PeerEvidence and self.peer.valid()
                and self.peer==peer and self.complete is True
                and type(self.remaining) is tuple and len(self.remaining)==0
                and ((operation is not None and _hex(operation,32)
                      and _hex(self.operation,32) and self.operation==operation and self.pause is None and pause is None)
                     or (operation is None and self.operation is None
                         and type(pause) is Pause and type(self.pause) is Pause
                         and _hex(self.pause.scope,64) and _hex(self.pause.generation,32)
                         and type(self.pause.epoch) is int and self.pause==pause)))


@contextmanager
def _write(conn):
    if conn.in_transaction is not False:
        raise GateError("Existing transaction cannot grant MCP admission")
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _schema(conn):
    rows=dict(conn.execute(
        "SELECT name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"))
    if rows!=dict(zip(_NAMES,_SCHEMA)):
        raise GateError("Unknown MCP fixture schema")
    if conn.execute("PRAGMA foreign_keys").fetchone()[0]!=1:
        raise GateError("MCP fixture foreign keys must be enforced")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise GateError("Invalid MCP fixture relationships")


def initialize_fixture(conn, scope, generation):
    """Only on a freshly allocated synthetic DB; never migrate or erase one."""
    if not _hex(scope,64) or not _hex(generation,32):
        raise GateError("Invalid synthetic scope/generation")
    if conn.in_transaction is not False:
        raise GateError("Existing transaction")
    conn.execute("PRAGMA foreign_keys=ON")
    with _write(conn):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1").fetchone():
            raise GateError("Fixture state already exists")
        for ddl in _SCHEMA:
            conn.execute(ddl)
        _schema(conn)
        conn.execute("INSERT INTO mcp_gate VALUES(1,?,?,?,0,'open')",(_PROTOCOL,scope,generation))


class FixtureGate:
    def __init__(self, conn, scope, generation):
        if not _hex(scope,64) or not _hex(generation,32):
            raise GateError("Unknown synthetic owner")
        if conn.in_transaction is not False:
            raise GateError("Existing transaction")
        conn.execute("PRAGMA foreign_keys=ON")
        self.conn,self.scope,self.generation=conn,scope,generation
        with _write(conn):
            self._state()

    def _state(self):
        _schema(self.conn)
        rows=self.conn.execute("SELECT protocol,scope,generation,epoch,mode FROM mcp_gate").fetchall()
        if len(rows)!=1:
            raise GateError("Missing or ambiguous MCP gate")
        protocol,scope,generation,epoch,mode=rows[0]
        if (protocol!=_PROTOCOL or scope!=self.scope or generation!=self.generation
                or type(epoch) is not int or epoch<0 or mode not in ("open","paused","sealed")
                or (mode!="open" and epoch==0)):
            raise GateError("Unknown MCP generation/state")
        # Do not silently bless corrupt/ambiguous peer or ticket records.
        peers=self._peers()
        active=set()
        for instance,operation in self.conn.execute("SELECT instance,operation FROM mcp_tickets LIMIT ?",(_MAX_OPERATIONS+1,)):
            if instance not in peers or not _hex(operation,32):
                raise GateError("Invalid MCP operation ticket")
            if peers[instance][1] is not None:
                raise GateError("Acknowledged MCP peer has unfinished operation")
            active.add((instance,operation))
        total=len(active)
        for instance,operation in self.conn.execute("SELECT instance,operation FROM mcp_completed LIMIT ?",(_MAX_OPERATIONS+1,)):
            if instance not in peers or not _hex(operation,32) or (instance,operation) in active:
                raise GateError("Invalid or replayed completed MCP operation")
            total+=1
            if total>_MAX_OPERATIONS:raise GateError("MCP fixture operation capacity exceeded")
        if total>_MAX_OPERATIONS:raise GateError("MCP fixture operation capacity exceeded")
        for _,ack in peers.values():
            if ack is not None and (type(ack) is not int or ack!=epoch or mode=="open"):
                raise GateError("Invalid MCP acknowledgement")
        if mode=="sealed" and any(ack!=epoch for _,ack in peers.values()):
            raise GateError("Sealed MCP state is incomplete")
        return mode,epoch

    def _peers(self):
        out={}
        for instance,role,pid,birth,ack in self.conn.execute("SELECT instance,role,pid,birth,ack FROM mcp_peers LIMIT ?",(_MAX_PEERS+1,)):
            if len(out)>=_MAX_PEERS:raise GateError("MCP fixture peer capacity exceeded")
            x=PeerEvidence(self.scope,self.generation,instance,role,pid,birth)
            if not x.valid() or instance in out:
                raise GateError("Invalid MCP identity")
            out[instance]=(x,ack)
        return out

    def _peer(self, peer):
        if type(peer) is not PeerEvidence or not peer.valid() or peer.scope!=self.scope or peer.generation!=self.generation:
            raise GateError("Unverified MCP peer")
        row=self._peers().get(peer.instance)
        if row is None or row[0]!=peer:
            raise GateError("Unknown or replaced MCP peer")
        return row

    def register(self, peer):
        with _write(self.conn):
            mode,_=self._state()
            if mode!="open" or type(peer) is not PeerEvidence or not peer.valid() or peer.scope!=self.scope or peer.generation!=self.generation:
                raise GateError("MCP registration refused")
            row=self._peers().get(peer.instance)
            if row is not None:
                if row[0]!=peer:
                    raise GateError("MCP instance identity changed")
                return
            if len(self._peers())>=_MAX_PEERS:raise GateError("MCP fixture peer capacity reached")
            try:
                self.conn.execute("INSERT INTO mcp_peers VALUES(?,?,?,?,NULL)",
                                  (peer.instance,peer.role,peer.pid,peer.birth))
            except sqlite3.IntegrityError:
                raise GateError("Duplicate MCP process identity") from None

    def admit(self, peer, operation):
        with _write(self.conn):
            mode,_=self._state()
            self._peer(peer)
            if mode!="open" or not _hex(operation,32):
                raise GateError("MCP operation not admitted")
            if self.conn.execute("SELECT 1 FROM mcp_completed WHERE instance=? AND operation=?",
                                 (peer.instance,operation)).fetchone():
                raise GateError("Completed MCP operation cannot be reused")
            total=self.conn.execute("SELECT (SELECT COUNT(*) FROM mcp_tickets)+(SELECT COUNT(*) FROM mcp_completed)").fetchone()[0]
            if total>=_MAX_OPERATIONS:raise GateError("MCP fixture operation capacity reached")
            try:
                self.conn.execute("INSERT INTO mcp_tickets VALUES(?,?)",(peer.instance,operation))
            except sqlite3.IntegrityError:
                raise GateError("MCP operation already admitted") from None

    def finish(self, peer, operation, *, cleanup):
        with _write(self.conn):
            self._state()
            self._peer(peer)
            if (type(cleanup) is not CleanupEvidence or
                    not cleanup.matches(peer,operation=operation)):
                raise GateError("MCP cleanup is not proved")
            if self.conn.execute("DELETE FROM mcp_tickets WHERE instance=? AND operation=?",
                                 (peer.instance,operation)).rowcount!=1:
                raise GateError("Unknown MCP ticket")
            # Tombstone is generation-scoped and retained in this fixture.
            # Do not GC/reuse operation IDs without a future proved policy.
            self.conn.execute("INSERT INTO mcp_completed VALUES(?,?)",(peer.instance,operation))

    def pause(self):
        with _write(self.conn):
            mode,epoch=self._state()
            if mode!="open" or epoch>=2**63-1:
                raise GateError("MCP gate is not open")
            new=epoch+1
            self.conn.execute("UPDATE mcp_gate SET mode='paused',epoch=? WHERE id=1",(new,))
            return Pause(self.scope,self.generation,new)

    def _pause(self, pause):
        mode,epoch=self._state()
        if (type(pause) is not Pause or type(pause.epoch) is not int
                or pause!=Pause(self.scope,self.generation,epoch) or mode!="paused"):
            raise GateError("Stale or unknown MCP pause")
        return epoch

    def acknowledge(self, peer, pause, *, cleanup):
        with _write(self.conn):
            epoch=self._pause(pause)
            self._peer(peer)
            if (type(cleanup) is not CleanupEvidence or not cleanup.matches(peer,pause=pause)
                    or self.conn.execute(
                    "SELECT 1 FROM mcp_tickets WHERE instance=? LIMIT 1",(peer.instance,)).fetchone()):
                raise GateError("MCP peer still has owned work")
            self.conn.execute("UPDATE mcp_peers SET ack=? WHERE instance=?",(epoch,peer.instance))

    def _drained(self,pause,inventory):
        epoch=self._pause(pause)
        if (type(inventory) is not InventoryEvidence or inventory.complete is not True
                or type(inventory.peers) is not tuple or type(inventory.pause) is not Pause
                or not _hex(inventory.pause.scope,64) or not _hex(inventory.pause.generation,32)
                or type(inventory.pause.epoch) is not int or inventory.pause!=pause):
            return False
        peers=self._peers()
        seen={}
        for peer in inventory.peers:
            if type(peer) is not PeerEvidence or not peer.valid() or peer.instance in seen:
                return False
            seen[peer.instance]=peer
        if seen!={key:value[0] for key,value in peers.items()}:
            return False
        return (all(ack==epoch for _,ack in peers.values())
                and self.conn.execute("SELECT 1 FROM mcp_tickets LIMIT 1").fetchone() is None)

    def drained(self,pause,inventory):
        with _write(self.conn):
            return self._drained(pause,inventory)

    def cancel(self,pause):
        with _write(self.conn):
            self._pause(pause)
            self.conn.execute("UPDATE mcp_peers SET ack=NULL")
            self.conn.execute("UPDATE mcp_gate SET mode='open' WHERE id=1")

    def seal(self,pause,inventory):
        """No reopen here: a verified successor/legacy transition is future work."""
        with _write(self.conn):
            if self._drained(pause,inventory) is not True:
                raise GateError("MCP state is not proved drained")
            self.conn.execute("UPDATE mcp_gate SET mode='sealed' WHERE id=1")
