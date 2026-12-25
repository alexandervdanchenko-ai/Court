# Windows MCP peer identity: dormant fixture and native acceptance

This source validates one injected synthetic observation against a previously
approved peer, profile, principal and executable binding. It does not open a
pipe or process, inspect the installed program, register a production peer,
prove completeness, or authorize exit/update. The existing transactional
FixtureGate still owns registration, tickets, pause epoch and cleanup proof.
A verified one-peer return is not InventoryEvidence.complete.

## Actual Windows adapter requirements (not implemented)

1. Establish an explicit local server endpoint with a restricted logon-SID
   DACL, reject remote clients, noninheritable endpoints and bounded message
   framing. Do not use the legacy unauthenticated GUI show/status pipe. Obtain
   the client PID and session from the server pipe handle via documented
   GetNamedPipeClientProcessId/GetNamedPipeClientSessionId, not client JSON.
2. Retain the exact independently bound process handle with only necessary
   query and SYNCHRONIZE rights. Recheck GetProcessId and GetProcessTimes
   creation FILETIME against the expected instance before/after each relevant
   boundary. Use zero-time WaitForSingleObject on the same live handle; only
   WAIT_TIMEOUT is the fixture's positive alive result. WAIT_OBJECT_0,
   WAIT_FAILED, inaccessible or closed handles, PID/creation mismatch are
   refusal, not quiescence. Never terminate a process or wait indefinitely.
   A PID returned by a pipe followed by OpenProcess alone does not establish
   that the opened process is the original client after a race or handle
   duplication. A verified launch/connection binding is still mandatory.
3. Match the exact process token and pipe client impersonation token user SID,
   authentication/logon identity and session. Check token operations and
   impersonation success; revert in all paths before privileged work. Wrong
   terminal/logon session, anonymous token, access denied or ambiguity refuse.
4. Bind the exact approved profile directory handle (not an environment
   variable or asserted path) and approved version image identity. Canonical
   final local path, non-reparse verified traversal, retained file/directory
   handles, volume serial plus FILE_ID_INFO and approved manifest hash are
   necessary. QueryFullProcessImageName returns a path, not a handle to the
   already mapped image. Hashing a file at that path does not prove the
   process mapped those same bytes after replacement or launch races. A
   trustworthy independently verified launch/mapped-image binding must be
   demonstrated; otherwise refuse. Do not assert this fixture implements it.
5. Establish a fresh private connection capability tied to exact
   scope/generation/instance/role and retained handles. Do not infer role
   solely from command line/name or trust request JSON. Challenge use must be
   single-use and bound to the exact connection and process instance; do not
   log secrets or put them in command arguments. Preserve retained capabilities
   through the relevant admission/drain checks; cached positive observations
   are not sufficient. Same-user malicious process resistance has not been
   established.
6. Only a separate owner-controlled admission mechanism covering every launch
   route can supply complete process inventory. A list of names, registered
   peers, empty registry, or successful per-peer observation is not complete
   native inventory. Existing unregistered/legacy/external hosts or unknown
   writers block global exit. Keep the current in-process update hold and
   global_exit_ready false; do not activate any endpoint or migration.

## Native acceptance still required on disposable Windows

- Exact approved inert launch/connection fixture, retained handle identities,
  SID/logon/session and profile/file identity, real verified image binding.
- PID reuse between lookup/open, process exit while pipe remains open,
  duplicated/inherited/transferred pipe handle, stale connection challenge,
  reused/closed/replaced process and image/profile handles, access denied.
- Other user/logon/session, remote client, unexpected role, noncanonical or
  reparse path, redirected path, image renamed/replaced after launch,
  wrong file ID/volume/hash, mapping proof failure.
- Fresh observation at registration, admission and pause/ACK; actual owner
  cleanup of DB, response and all externally owned resources. Incomplete
  inventory, unknown legacy process, new admission after pause block.
- No forced termination, no actual user profile, no real MCP hosts/documents.
  Separate explicit reversible cancel/seal and successor acceptance required.

The opaque objects in the Python fixture are only test stand-ins for retained
independently proven native capabilities. They are not cryptographic tokens or
Windows handle authentication. No proof is inferred from construction.

## Microsoft primary API references

- [GetNamedPipeClientProcessId](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getnamedpipeclientprocessid)
- [GetNamedPipeClientSessionId](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getnamedpipeclientsessionid)
- [Named Pipe Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)
- [CreateNamedPipeW](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew)
- [GetProcessId](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocessid)
- [GetProcessTimes](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesstimes)
- [Process access rights](https://learn.microsoft.com/en-us/windows/win32/procthread/process-security-and-access-rights)
- [WaitForSingleObject](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject)
- [ImpersonateNamedPipeClient](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-impersonatenamedpipeclient)
- [GetTokenInformation](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-gettokeninformation)
- [QueryFullProcessImageName](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-queryfullprocessimagenamea)
- [GetFileInformationByHandleEx](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getfileinformationbyhandleex)
- [FILE_ID_INFO](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_id_info)
- [Obtaining file name from handle](https://learn.microsoft.com/en-us/windows/win32/memory/obtaining-a-file-name-from-a-file-handle)
