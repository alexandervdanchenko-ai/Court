# Windows duplicate guard: negative native result and isolated diagnostic

Status: BLOCKED, no production or end-to-end pipe proof. Prior isolated tree
6d305ac0590ae83b1ee437adb427ab26579a6b5d (parent e689eb2) native test stopped
at first duplicate check: 1 failed, 0 child starts, no socket/process/force
attempt, source exact before/after. The protected single-logon DACL readback
and remote-rejection/single-instance flags were already checked. The attempted
second creation of the same own random max1 endpoint returned no valid
handle, but the result was not documented ERROR_ACCESS_DENIED (5). The actual
other numeric error was not recorded. The endpoint was closed and test
process exited normally. Do not retry the same failed case or treat an
unrecorded error as success.

## Official documentation

Microsoft [CreateNamedPipeW](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew)
documents FILE_FLAG_FIRST_PIPE_INSTANCE duplicate failure as
ERROR_ACCESS_DENIED and separately defines nMaxInstances (1 through 255).
[Named Pipe Operations](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-operations)
says servers can create more instances only within the configured maximum.
The documentation reviewed does not specify which check takes precedence
when max1 is already occupied and FIRST_PIPE_INSTANCE is also requested.
[Named Pipe Client](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-client)
describes ERROR_PIPE_BUSY for client CreateFile, not a basis to accept that
code for server CreateNamedPipe. Do not infer the unexplained native error.

## Separate max2 diagnostic (static, not yet run)

Use a fresh unpredictable disposable local fixture name, same protected
single-logon DACL/readback, remote-client rejection/readback, noninheritable
server, and FILE_FLAG_FIRST_PIPE_INSTANCE on both calls. Configure max2
only in this separate no-client/no-child diagnostic, so the first instance
does not exhaust the nominal maximum. Verify exact max2 readback and security.
Attempt the second creation once, capture numeric GetLastError immediately,
require the exact INVALID_HANDLE_VALUE and ERROR_ACCESS_DENIED (5). Any
unexpected valid handle is closed immediately and is failure. Close both own
handles; no client/child/connection, no remote access. No retry on denial
or unknown result. Explicit opt-in COURTMON_NATIVE_MCP_DUPLICATE_GUARD_FIXTURE=1,
only this diagnostic test with no subprocess/socket starts, after review and
native slot authorization.

Even if this separate diagnostic passes, main max1 challenge gate remains
strict and remains blocked until independently resolved. No alternate error
is accepted, no disabling FIRST flag, no max2 production server, no global
exit/activation, no mapped-image or complete inventory claim.
