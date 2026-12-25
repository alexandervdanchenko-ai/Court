"""MCP serve-side binding of the existing transactional fixture authority.

Only a future trusted local adapter may supply peer evidence, exact scoped
gate connections and a positive external-resource cleanup verifier. Nothing
here creates a production registry, infers identity from PID/JSON or permits
global exit. No CLI/env flag activates this runtime.
"""
from dataclasses import dataclass
import threading
import uuid

from .personal_mcp_admission_fixture import FixtureGate, GateError, PeerEvidence

_ROLES={"court-monitor":"court","consultant":"consultant","consultant-flash":"flash"}


@dataclass(frozen=True)
class _Ticket:
    operation: str
    tool: str


class McpPeerRuntime:
    """One exact peer, owned tickets; SQLite calls use thread-owned connections."""

    def __init__(self, peer, gate_scope, resource_cleanup):
        if (type(peer) is not PeerEvidence or not peer.valid() or
                not callable(gate_scope) or not callable(resource_cleanup)):
            raise GateError("Unverified MCP runtime adapter")
        self._peer=peer
        self._gate_scope=gate_scope
        self._resource_cleanup=resource_cleanup
        self._lock=threading.RLock()
        self._registered=False
        self._faulted=False
        self._owned={}

    def _gate(self, gate):
        if (type(gate) is not FixtureGate or gate.scope!=self._peer.scope or
                gate.generation!=self._peer.generation):
            raise GateError("MCP gate identity mismatch")
        return gate

    def register(self, server_name):
        with self._lock:
            if (self._registered or self._faulted or
                    _ROLES.get(server_name)!=self._peer.role):
                raise GateError("MCP serve owner mismatch")
            try:
                with self._gate_scope() as gate:
                    self._gate(gate).register(self._peer)
            except BaseException:
                self._faulted=True
                raise
            self._registered=True

    def admit(self, tool):
        """Called before dispatch/enqueue, never from untrusted JSON identity."""
        with self._lock:
            if not self._registered or self._faulted:
                raise GateError("MCP peer admission unavailable")
            item=_Ticket(uuid.uuid4().hex,tool if type(tool) is str else "")
            # Keep local ownership from before the transactional admission.
            # A normal GateError (paused/denied) is not an admitted ticket.
            self._owned[item.operation]=item
            admitted=False
            try:
                with self._gate_scope() as gate:
                    self._gate(gate).admit(self._peer,item.operation)
                    admitted=True
            except GateError:
                # A context-exit failure could follow a committed admission;
                # retain ambiguity if the transactional admission succeeded.
                if admitted:
                    self._faulted=True
                else:
                    self._owned.pop(item.operation,None)
                raise
            except BaseException:
                self._faulted=True
                raise
            return item

    def fault(self, ticket):
        with self._lock:
            self._faulted=True

    def finish(self, ticket, *, db_closed, response_flushed):
        """Release only after owner-thread DB and external-resource proof."""
        with self._lock:
            if (type(ticket) is not _Ticket or self._owned.get(ticket.operation) is not ticket
                    or self._faulted or db_closed is not True or response_flushed is not True):
                self._faulted=True
                return False
            try:
                cleanup=self._resource_cleanup(self._peer,ticket)
                with self._gate_scope() as gate:
                    self._gate(gate).finish(self._peer,ticket.operation,cleanup=cleanup)
            except BaseException:
                self._faulted=True
                return False
            self._owned.pop(ticket.operation)
            return True

    def acknowledge(self, pause):
        """Only trusted control plane may call; no IPC/JSON-RPC tool exists."""
        with self._lock:
            if not self._registered or self._faulted or self._owned:
                return False
            try:
                # Adapter must return fresh evidence for this exact pause,
                # not an old positive Boolean or an operation-level proof.
                cleanup=self._resource_cleanup(self._peer,pause)
                with self._gate_scope() as gate:
                    self._gate(gate).acknowledge(self._peer,pause,cleanup=cleanup)
                return True
            except BaseException:
                return False
