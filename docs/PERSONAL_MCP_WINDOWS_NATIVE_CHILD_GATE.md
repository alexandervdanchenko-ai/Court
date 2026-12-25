# Explicit own-child Windows acceptance gate

This is a test-only companion to the synthetic Windows identity contract.
It is not a trusted production adapter, native peer registration, mapped
image attestation, named-pipe client authentication or complete inventory.

The opt-in test launches only its own new disposable base Python interpreter
with the exact adjacent inert child script, hidden and with anonymous stdio.
It does not inspect the installed application, open existing processes,
create a named listener, use network, access documents/DB, or terminate any
process. The parent retains its CreateProcess handle from subprocess.Popen;
it compares GetProcessId/GetProcessTimes creation time and zero-wait state
before/after observation, matches the child self-observation on GetCurrentProcess,
and corroborates token session with ProcessIdToSessionId. Token SID bytes are
hashed only in memory; session/authentication LUID and other native facts
stay in memory. A fresh anonymous-channel challenge compares the facts and
returns only a Boolean. No SID/logon/session/token values or digests are
printed or persisted. The challenge is a fixture equality check, not a
production authentication protocol.

The parent sends ordinary exit on success/mismatch, or closes the anonymous
stdin on failure. The child owns an eight-second bounded deadline with
single-threaded PeekNamedPipe on only its own anonymous stdin; it exits
normally even with no parent command. Parent waits are bounded. No kill,
TerminateProcess or broad scan is allowed, even on timeout. A failure is an
unverified gate; no retry by bypass or force.

After ordinary exit, the same retained process handle must become signaled
and preserve its PID/creation time with a nonzero exit time. This tests one
owned child; actual PID reuse, external host ownership, connection handle
duplication, native named-pipe DACL/impersonation, mapped-image/file identity,
complete process inventory and global admission remain separate gates.

Run only on isolated Windows, explicitly set
COURTMON_NATIVE_MCP_CHILD_FIXTURE=1 in a synthetic test environment, use the
exact verified child source and base interpreter, permit just this one
explicit child command per test, deny all other subprocess/socket actions,
and never set this flag in normal production startup.

Official API references:
- [PeekNamedPipe](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-peeknamedpipe)
- [Anonymous pipe operations](https://learn.microsoft.com/en-us/windows/win32/ipc/anonymous-pipe-operations)
- [GetCurrentProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getcurrentprocess)
- [GetProcessId](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocessid)
- [GetProcessTimes](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes)
- [WaitForSingleObject](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject)
- [GetTokenInformation](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-gettokeninformation)
