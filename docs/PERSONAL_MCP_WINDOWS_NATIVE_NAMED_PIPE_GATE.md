# Explicit own-child local named-pipe Windows gate

This is a test-only companion to the synthetic Windows identity contract and
the own CreateProcess handle test. Never a production endpoint, actual MCP
host, user application, mapped-image proof or complete inventory.

The test generates one unpredictable local name in the CourtMonitorFixture
namespace. It creates a single noninheritable server instance with
FILE_FLAG_FIRST_PIPE_INSTANCE, FILE_FLAG_OVERLAPPED and
PIPE_REJECT_REMOTE_CLIENTS. The DACL is protected and contains exactly one
allow ACE, the current process's own logon SID, not a broad user SID ACE.
Read back the actual DACL, protected bit, ACE SID/count/mask and server/buffer
instance flags. Refuse on any unsupported or unproved result. A second
creation of that same own fixture name must fail with ERROR_ACCESS_DENIED.
No remote connection is attempted. The GetNamedPipeInfo API page does not
list the remote flag among ordinary flags, but Microsoft's HLK test explicitly
checks it; this fixture requires actual readback and does not infer a positive
result when absent.

Only after endpoint policy passes, launch the exact inert base-interpreter
child (hidden) and send the disposable name over its existing anonymous stdin.
The parent keeps the actual CreateProcess handle. Server
GetNamedPipeClientProcessId/SessionId must match that exact observed owned
child before and after the fixed bounded challenge; repeat alive
PID/creation/token/session equality on the retained handle. Child
self-observation compares a fresh digest challenge, returning only equality
Boolean, including a wrong-digest negative case. No identifiers, SIDs, token
values, pipe names, challenge values or digests are printed/persisted.
The digest is fixture-only equality, not production authentication.

Server and child use bounded overlapped I/O, individual event and native
allocation per operation. On timeout, CancelIoEx is only a request: wait
boundedly and check a known terminal GetOverlappedResult. If terminal result
is unknown, retain the native VirtualAlloc buffer, event and own pipe handle
until natural test process exit and fail the gate. Never free/reuse pending
memory, force a process, or claim cleanup. A no-client own-connect timeout
test requires proved terminal cancellation. Child has an independent bounded
deadline and normal exit command; parent waits boundedly, no kill on failure.

This does not test a different user/logon, real remote client, impersonation
token, duplicated/inherited client handle, PID reuse, mapped image identity,
external host ownership, complete native inventory or production coordinator.
No global exit/activation changes. Do not run outside disposable isolated
Windows test context. Explicit opt-in
COURTMON_NATIVE_MCP_NAMED_PIPE_FIXTURE=1; allow only exact own child command.

Official references:
- [CreateNamedPipeW](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew)
- [Named Pipe Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)
- [GetSecurityInfo](https://learn.microsoft.com/en-us/windows/win32/api/aclapi/nf-aclapi-getsecurityinfo)
- [GetNamedPipeInfo](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-getnamedpipeinfo)
- [Microsoft HLK remote rejection test](https://learn.microsoft.com/en-us/windows-hardware/test/hlk/testref/e3bcbd3f-3e9c-484a-a587-3c081cb28f7a)
- [GetNamedPipeClientProcessId](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getnamedpipeclientprocessid)
- [GetNamedPipeClientSessionId](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getnamedpipeclientsessionid)
- [ConnectNamedPipe](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-connectnamedpipe)
- [CancelIoEx](https://learn.microsoft.com/en-us/windows/win32/api/ioapiset/nf-ioapiset-cancelioex)
- [GetOverlappedResult](https://learn.microsoft.com/en-us/windows/win32/api/ioapiset/nf-ioapiset-getoverlappedresult)
