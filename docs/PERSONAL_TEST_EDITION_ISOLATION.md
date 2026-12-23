# Personal Windows test edition — required isolation and release gate

**Current status: not safe to build/install as a separate test edition.**
The source-only preflight is intentionally nonzero. It does not create files,
launch a process, change Windows settings, install, migrate or read a user
profile/database. It has no override. It can diagnose known stable consumers:

```text
python tools/personal_test_preflight.py --source-root <explicit source checkout>
```

Exit 2 = blocked. Marker absence alone never passes. The long-term
implementation must replace the diagnostic gate with a reviewed build gate
that actually verifies the separate edition and native acceptance evidence.

## Proposed compile-time test identity

- Personal LINE, same noncommercial/no-account semantics as the owner's
  stable program; not the commercial local pilot or a license bypass.
- Fixed per-user roots: `%LOCALAPPDATA%\CourtMonitor-personal-test\app`
  and `%LOCALAPPDATA%\CourtMonitor-personal-test\data`. The app and data
  must be separately owned and uninstall must retain data. Cases, DB,
  logs, caches, browser profile/state and backups all remain under data.
- Unique AppId `{7EC5A194-9AE1-4B5D-B753-AF7C4AAD3939}`, AUMID
  `Danchenko.CourtMonitor.PersonalTest`, Start label
  `CourtMonitor — персональная тестовая версия`,
  launcher `CourtMonitorPersonalTest.exe`, version executable/product
  manifest equally distinct. IPC namespace `CourtMonitor-PersonalTest-v1`
  plus hash of exact Windows SID; same namespace for Ego tasks but own state.
- Always resolve LocalAppData from Windows and verify canonical ACL, owner,
  volume and reparse-free path. Never accept /DIR or COURTMON_HOME as
  sufficient isolation. Reject foreign listener, named pipe, browser profile,
  process path/creation-time/owner mismatch; never kill based on executable
  name alone. CDP/GAS/test browser port must be allocated independently,
  bound only to loopback, and ownership confirmed; no reuse stable endpoint.
- No stable home.txt/migration or Documents, OneDrive, old profiles/settings,
  case folder defaults or data import. New synthetic empty registry by
  default. Real-data import is a separate deliberately approved copy workflow.
- Initially no autostart, scheduled monitor, automatic updates, external
  sync, calendar publishing, Telegram, web/tunnel, remote MCP, or Cloudflare;
  no installer after-install/before-uninstall retargeting of stable Claude
  Desktop/MCP config; no inherited credentials or automatic external calls.
  Explicit court-source smoke/monitor activation is future separate acceptance
  on isolated synthetic/public cases, not this gate.
- No commercial licensing/account code added. No signed release or user
  installation from this candidate.

## Proven blockers in personal source 28cc69c8ba4345790526da1ba1f6f914182c92ff

| Source | Isolation work still required |
|---|---|
| installer/CourtMonitor.iss | stable AppId, AUMID, root, launcher, desktop/Run retarget and Claude install/uninstall hooks |
| launcher/launcher.c, courtmon/layout.py | stable version prefix, manifest, launcher/root/rollback and cleanup; isolated publisher and version pointer |
| main.py | stable AUMID, external hooks before UI, migration, update cleanup and startup service calls |
| courtmon/datamove.py, paths.py | stable home pointer and Documents/custom-case-path fallback |
| courtmon/appctl.py | stable named pipe, broad image-name discovery/maintenance; exact own process identity |
| courtmon/service.py | stable Run value; normal automatic external monitoring/services must not activate by default |
| courtmon/updater.py | stable update/download/legacy scan; no stable requests/retarget/cleanup |
| courtmon/ego.py, cdp.py, gas.py | shared Ego space, profile/port/state; distinct private test browser endpoint |
| courtmon/claude_desktop.py | global MCP names, config retarget; test never modifies these |
| .github/workflows/build.yml | stable package/release artifact naming; no CI/release repurposing |

## Native acceptance before an installer exists

1. Ordinary Windows user, separate synthetic home; verify canonical exact
   install/data paths and ownership, no junction/reparse, no admin service.
2. Install while stable program is open. Verify distinct registry uninstall
   ID, Start shortcut, taskbar/window, launcher, version pointer, IPC,
   browser profile and process identity. Stable DB, settings, home pointer,
   registry Run entry, shortcut, Claude config, browser and processes remain
   byte-for-byte unchanged where safe to assert without accessing private data
   (use synthetic stable fixture first, not the user's real profile).
3. Empty synthetic case DB, no connection or service startup; explicit
   isolated court fixture checks only. Test public access, error/retry cleanup,
   denied occupied ports/foreign PID, no accidental stable process closure.
4. Close/rollback/update simulation/uninstall test edition. Never delete
   stable files or the test data root; no leftover listening endpoint,
   background process, global rule, or Run entry.
5. Native tests and reviewed exact source/package hashes, then explicit
   approval for test installer delivery. Do not overwrite stable release.

## First consumer integration (source-only)

`courtmon/personal_test_config.py` is default-false and has no runtime env/CLI switch. `courtmon/personal_test_scope.py` calculates the proposed identity using Windows shell LocalAppData and process-token SID; native calls, ACL/owner and race-free path creation remain unverified. It rejects existing reparse points. The first entry in `main.py` refuses TEST mode before layout locks, installer maintenance hooks, MCP, DB or application startup. `layout.py` selects isolated root and launcher/executable namespace, refuses a stable version root and external retarget; `paths.py` ignores stable/home/custom-case settings in TEST mode; `datamove.py` does not apply or consume a move plan and refuses transfer/rewrites/process inspection; `appctl.py` derives isolated IPC and refuses transport/process/update commands while isolation is incomplete. Stable default and existing path behavior unchanged.

This is NOT a runnable installer. The gate and bootstrap remain blocked. Still required: launcher C + dedicated manifest and Inno product identity; exact package verification and native ownership; Run/Claude/MCP external consumers; updater and cleanup; startup services, backup/case UI and external transports; browser/Ego/CDP/GAS endpoint ownership and separate profile. No actual user or stable profile has been accessed. Native Windows API, process/user ownership and all runtime consumers must be tested before allowing TEST bootstrap.

## Second consumer block: installer/launcher/manifest identity (source only)

- New dedicated Inno source `installer/CourtMonitorPersonalTest.iss`: unique identity and fixed app root, dedicated Setup name, staged version paths, only Start shortcut; no registry/Run/desktop/Claude hooks or recursive uninstall deletion. It unconditionally refuses compilation and both InitializeSetup/InitializeUninstall return false. The proper native transaction and exact-root ownership checks are still required.
- Dedicated C translation unit `launcher/personal_test_launcher.c` selects the distinct `CourtMonitorPersonalTest-` version executable prefix and exact VID match; compile-time #error and runtime return before any file/process operation remain. Default stable launcher uses the original prefix. Native C/Inno build has NOT been run.
- Python manifest declares a distinct `CourtMonitorPersonalTest` / `personal-test` product identity. Test verification refuses stable manifests, missing test launcher, reparse links and wrong identity; stable verification retains legacy compatibility while rejecting explicit TEST manifests. Package creation and all layout mutation paths refuse TEST mode before touching source or destination. TEST pointer reads only its exact root/current/previous. Main bootstrap still blocked.

No setup, package, native executable, user file or system change was produced by this block. Future steps remain exactly the runtime, native ownership, staged installation and uninstall boundaries from the prior section.


## Third consumer block: legacy updater containment (source only)

TEST disables legacy release lookup, download/cache, migration, old-install cleanup, handover, schema/backup hooks, and Run/Claude/shortcut retarget before touching input, network, settings or filesystem. Startup cleanup is a no-op in TEST. Stable migration keeps ordinary behavior but excludes the dedicated TEST executable prefix and profile root from old-executable command detection, shortcut retarget and retirement candidates. The compiled default flag remains false; no separate update channel has been enabled. Four offline regression methods (including 28 denied call subtests) passed in an isolated in-memory Python run; no native registry, COM, process ownership, build or installation was tested. Main, installer, launcher and layout mutation gates remain closed. Direct startup service/Run/Claude hooks and browser ownership remain separate blockers.


## Fourth consumer block: external startup hooks (source only)

Before accessing the database, timers or pools, TEST refuses creation of the legacy Service. Direct task scheduling, ticks, Telegram client/token/pair/invite/start/stop, web apply/stop and sync-now refuse the same scope. Windows Run status is false without registry access; both enable and disable refuse before any registry operation. All Claude Desktop configuration/registration/retarget/removal/status/report paths refuse before file discovery, even with caller-provided explicit paths and entries. Direct MCP database factory, request handler, transport and main refuse before database, protocol or logging; consultant MCP routes through that main. The stable personal default retains unauthenticated MCP ping, registration shape and normal Run behavior. Four test methods including 29 denial cases pass in actual in-memory Python with Qt/provider stubs and mocked registry, without Windows service/native calls. No installer, build, real settings or external service was touched. Remaining native browser ownership/isolation, standalone external transports, backup and startup consumers require review; all existing TEST compilation/bootstrap/mutation gates remain closed.


## Fifth consumer block: browser transport containment (source only)

TEST refuses the legacy Chrome/CDP browser factory, profile launch/attach, WebSocket, tab operations, idle cleanup and shared state markers before network, process, profile or file operations. Ego refuses discovery, bridge port and state, launch, RPC, tab and closure operations. GAS refuses profile/port/credential reads and every guarded browser operation (including direct supplied tabs, login, snapshots and form submission helpers); parsing and unrelated pure helpers remain available. Stable explicit browser paths and cleanup refuse the reserved TEST profile root and Ego namespace, without altering the default stable engine, port or space. Existing stable CDP idle cleanup still requires actual profile ownership; future TEST must verify exact native profile/endpoint/process ownership, user SID/ACL, collision-free port choice and dedicated Ego isolation before bootstrap. Five regression methods, including 81 denial subtests, passed in actual in-memory Python with requests/paths mocked; no native browser, network, user system or files were accessed. All compilation/bootstrap/mutation gates remain closed. Other standalone external transports and native acceptance remain unverified.


## Sixth consumer block: backup and restore isolation (source only)

TEST denies legacy backup directory resolution, enumeration, explicit/default source copying, pruning, integrity checks, daily backup, restore requests/apply and log rotation before settings, paths, SQLite or filesystem I/O. Stable backup/restore APIs refuse explicitly named paths containing the reserved TEST root; pending restore from that root returns an informative refusal without consuming the marker. Ordinary stable backup naming, retention and daily behavior remain unchanged. The reserved-root filter is a lexical extra barrier, not a native canonical path/ownership or reparse defense. Four regression methods (18 denial subtests) pass in actual in-memory Python including a real SQLite :memory: integrity check and mocked paths; no native user files, backups or restore were accessed. TEST must later have a verified separate backup policy including source/import confirmation, exact canonical path/ACL/owner, symlink/reparse and restore transaction checks. Bootstrap/build/mutation gates unchanged; other standalone external transports and native acceptance remain unverified.


## Seventh consumer block: web and Cloudflare tunnel isolation (source only)

TEST denies legacy web DB, credentials and route handling, HTTP server initialization/start/stop/status and authentication, direct web API calls (including 35 registered case APIs), notifications and published-address retarget. Tunnel state/discovery, adoption, PID inspection/termination, executable download, DNS/HTTP probes, watchdog and worker launch fail before accessing network, process or filesystem. Stable tunnel handling excludes the reserved TEST executable root and state path; if process executable cannot be examined it no longer assumes ownership. This named-root filter is not full process identity/ACL or native canonical path verification. Stable configuration/password-cookie semantics and ordinary mocked tunnel operation remain unchanged. Four methods with 78 denial subtests pass in actual in-memory managed Python. A Windows Python 3.13 environment was reachable but its PTY source transfer was corrupted before execution, so no native test result is claimed. No socket, process, real configuration, actual user file, or tunnel was launched or changed. TEST compilation/bootstrap/mutation gates remain closed; standalone Telegram, calendar, Cloudflare Worker/GitHub Pages, mobile and sync transports and native acceptance remain unverified.


## Eighth consumer block: Telegram and remote calendar isolation (source only)

TEST denies all direct Telegram Bot API constructors and methods before token parsing, session construction, webhook deletion, update polling or message/attachment/command fanout. CalDAV connection, discovery, calendar create/put/delete and synchronization refuse before credentials, database or transport; GitHub Gist feed event extraction, dedicated token read, publish/rotate/delete and low-level HTTP refuse before I/O, even when supplied an explicit client or session. Remote calendar status is disabled and published links are empty without reading settings in TEST. Local .ics serialization remains available. Ordinary stable mocked Telegram and CalDAV request formats and feed URL behavior are unchanged. Four methods with 23 denial subtests and four dark-status assertions passed in both managed Python and native Windows Python 3.13 on the user's laptop using exact in-memory source and mocks (no persistent files, real accounts, network, or system operations). This is not a native integration/release test; actual external services were not used. TEST compilation/bootstrap/mutation gates remain closed. Direct legacy mobile/sync, Cloudflare Worker/GitHub Pages and further native acceptance remain unverified.


## Ninth consumer block: shared/mobile sync and redirect publications (source only)

TEST disables direct legacy shared-folder node identity/key/root/status, journal serialization/reading/export/import, remote-entry application/retry, heartbeat/leave/claims, enable/disable and synchronization cycles before settings, database or filesystem access. Local schema installation and pure encryption helpers remain available for future isolated local data. Mobile snapshots, pairing-code credentials, remote commands and alternate GitHub Gist feed refuse; mobile Gist status/token return disabled/empty without reading settings. Standalone Cloudflare Worker and GitHub Pages creation/update/credential/request entrypoints refuse before I/O, even with caller-provided sessions; published URLs are empty. Stable shared roots explicitly containing the reserved TEST namespace are refused before writes/reads, and ordinary stable root/token and mocked request formats remain unchanged. Six regression methods (55 TEST refusal subtests plus 13 stable reserved-root refusal cases) passed in actual managed Python and native Windows laptop Python 3.13 (four sync/mobile methods and two redirect methods), in-memory exact code with injected synthetic fixtures; no real user files, settings, credentials, network or system changes. This is not a native deployment test. TEST remains compile/bootstrap/mutation blocked. Native acceptance still needs canonical path handle and ACL/owner/SID checks, reparse/junction and race safeguards, distinct browser and process/IPC/port ownership, staged signed installer/update/rollback/uninstall transactions with synthetic stable fixture and explicit safe TEST startup policy. Other direct consumers outside these audited modules remain to be inventoried; no claim that isolation is complete.


## Tenth consumer block: read-only native directory ownership evidence (source only)

New `personal_test_ownership.py` is an observational preflight, not an installer or mutation permission. Its only current-user entrypoint refuses stable mode and derives Windows shell LocalAppData and process-token SID itself (no caller-provided identity). It opens each existing exact reserved-root component with READ_CONTROL/FILE_READ_ATTRIBUTES, OPEN_EXISTING and OPEN_REPARSE_POINT, holding handles without delete sharing until the chain check completes. It checks normalized exact DOS component names, directory/reparse attributes, fixed NTFS volume with persistent ACLs, volume/file IDs, and requires exact current-user owner plus protected nonempty root DACL with no untrusted grant or unsupported ACE; all failures have generic messages. The evidence handles close on success or failure and the function returns no path/handle/authority. It is not connected to bootstrap, packaging, writes or any actual TEST profile.

Seven tests passed in native Windows Python 3.13 using exact source in memory: six synthetic methods including 24 denial subtests and handle cleanup/current-user binding; one explicitly opted-in native read-only method successfully queried existing system directory handle/volume/ACL metadata, refused its ACL as a TEST root, and refused opening a uniquely named nonexistent synthetic directory. No fixture directory was created because the execution policy was read-only; no user/stable files, actual reserved profile, registry, ACL mutation or privilege change was used, and no private paths/SIDs were printed. Native shell/current-token identity retrieval and proposed dedicated namespace also passed independently. Positive protected-root chain is still synthetic; real positive fixture, canonical handle-relative creation/mutation and TOCTOU/race controls, exact inherited ancestor security, process/browser/IPC/port ownership and staged install/update/rollback/uninstall remain unverified. Bootstrap/build/mutation gates unchanged.

Win32 API references: [CreateFileW](https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-createfilew), [GetFinalPathNameByHandleW](https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-getfinalpathnamebyhandlew), [GetVolumeInformationByHandleW](https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-getvolumeinformationbyhandlew), [GetSecurityInfo](https://learn.microsoft.com/windows/win32/api/aclapi/nf-aclapi-getsecurityinfo), [GetAclInformation](https://learn.microsoft.com/windows/win32/api/securitybaseapi/nf-securitybaseapi-getaclinformation), [GetAce](https://learn.microsoft.com/windows/win32/api/securitybaseapi/nf-securitybaseapi-getace).


## Eleventh consumer block: positive native synthetic ownership fixture

The observational native root verifier was exercised on Windows Python 3.13 using a uniquely named empty disposable fixture on D:, not actual LocalAppData or any working profile. Normal scoped approval allowed ordinary-account creation (no UAC or privilege widening). Structure: `D:\\CourtMonitor-TEST-OwnershipFixture-<32 lowercase hexadecimal characters>\\LocalAppData\\CourtMonitor-personal-test`, plus `JunctionBase` immediately inside the fixture pointing to that synthetic LocalAppData. The reserved child was given a protected DACL with current user as owner and only user, SYSTEM, and builtin Administrators full-control grants. The positive exact native path/volume/ACL chain and handle checks passed. The ordinary restricted execution token could open the fixture ancestors/junction but correctly received Win32 access denied (5) for both FILE_READ_ATTRIBUTES and READ_CONTROL on the protected child; read-only evidence under the approved normal account passed. The actual native junction had the reparse attribute and the exact chain verifier refused it. Seven preceding methods plus the new positive/negative fixture method = eight native tests passed. No ACL or permission on any other path changed.

The opt-in test `PersonalTestOwnershipNativeFixture` requires the existing uniquely named fixture and environment variable `COURTMON_OWNER_NATIVE_FIXTURE` set only in the test process to the synthetic LocalAppData path; it validates the fixed D: namespace and performs metadata reads only. Do not create the fixture without separate normal scoped filesystem approval. The test does not provision ACLs itself. After testing, exact fixture paths, directory attributes, target and emptiness were verified; the junction and three known empty directories were removed nonrecursively, and absence was verified. No actual user files, settings, registry, stable installation, network, or TEST launch was involved. The verified positive fixture does not establish safe handle-relative mutation, ancestor race defense, process/browser/IPC/port ownership or staged install/update/rollback/uninstall. All compilation/bootstrap/mutation gates remain closed.


## Twelfth consumer block: native local IPC exclusivity fixture (source only)

`personal_test_ipc_fixture.py` provides a native kernel-object diagnostic strictly limited to a unique synthetic fixture name (`CourtMonitor-IPC-OwnershipFixture-<32 lowercase hexadecimal characters>`). It refuses stable, actual TEST, UNC/remote, malformed or caller-supplied path namespaces before native operations. Uses explicit protected current-user owner/DACL with only current user, SYSTEM, builtin Administrators file full-access grants, noninheritable handle, one instance, `FILE_FLAG_FIRST_PIPE_INSTANCE`, and `PIPE_REJECT_REMOTE_CLIENTS`. The actual owner+DACL descriptor is read through the server handle and compared with the required descriptor; Windows maps generic-all rights to file-all, so the exact file-all descriptor is requested directly. Native server handle metadata must show current process PID and one server instance. The duplicate fixture reservation fails closed without connecting to, removing, stopping or otherwise manipulating the existing owner. The own handle close return is checked and descriptor allocations freed. No client connect, traffic, credential, port, user path, production IPC or TEST launch is available from the diagnostic.

Three methods passed in native Windows Python 3.13 laptop (eight invalid-name refusals, exact descriptor syntax, actual kernel object ownership/exclusivity/own-handle closure and a second independent unique name). Earlier native trials observed Win32 231 (PIPE_BUSY) on immediate reuse of a recently closed same fixture name in restricted and normal accounts; no automatic reclaim or retry is implemented, busy is treated as unavailable and no claim of immediate name reuse is made. No files or registry changes, no actual stable/test IPC name, no socket or network use. This proves a narrow native fixture primitive only. Future production endpoint needs actual verified exact user/SID namespace, executable image/create-time/token identity, client/server authentication and race-safe lifetime; no production pipe is created by this module. Handle-relative file creation/mutation and staged install/update/rollback/uninstall remain unverified. Bootstrap/build/mutation gates unchanged.

References: [CreateNamedPipeW](https://learn.microsoft.com/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew), [GetNamedPipeServerProcessId](https://learn.microsoft.com/windows/win32/api/winbase/nf-winbase-getnamedpipeserverprocessid), [GetNamedPipeInfo](https://learn.microsoft.com/windows/win32/api/namedpipeapi/nf-namedpipeapi-getnamedpipeinfo), [Named pipe security and access rights](https://learn.microsoft.com/windows/win32/ipc/named-pipe-security-and-access-rights), [GetSecurityInfo](https://learn.microsoft.com/windows/win32/api/aclapi/nf-aclapi-getsecurityinfo).


## Thirteenth diagnostic: metadata-handle rename race (native synthetic fixture)

The read-only ownership primitive is deliberately observational. An explicitly opted-in native Windows test uses a newly created unique empty fixture `D:\CourtMonitor-TEST-HandleRaceFixture-<32 lowercase hexadecimal characters>`; no actual LocalAppData, working or TEST profile, ACL changes, file contents, network, registry or installer are accessed. It attempts renames only inside the fixture while the original parent and child metadata handles are held, verifies identity via volume serial and file index, and restores/removes only known ordinary empty directories nonrecursively with exact path and reparse checks.

On the observed Windows laptop, the child rename **succeeded even while the metadata-only handle with no FILE_SHARE_DELETE remained held**; the parent rename with both handles held was refused. While the original child handle remained held, creating a replacement at the original name produced the same canonical path and volume identity but a different file index. The test restores the original child, verifies its identity, and demonstrates replacement after both handles are released too. One opt-in method passed, confirming the negative security observation rather than claiming that rename was prevented. A safe native denial on another Windows environment is acceptable; the post-release substitution check is required either way. The fixture was removed and its absence verified.

**This invalidates relying on held READ_CONTROL/FILE_READ_ATTRIBUTES-only handles or no-delete sharing as a general path-mutation authorization.** A future writer must prove handle-relative/no-follow creation and mutation semantics, compare expected/reopened identities and security descriptors at each boundary, and fail closed on mismatches, including path substitution while metadata handles remain open. No mutation authority is exposed by this test and no production writer is introduced. TEST bootstrap, compile, installer and mutation gates remain hard-blocked. Run only with explicit scoped approval and `COURTMON_OWNER_RACE_FIXTURE=1`; native installer/update/rollback/uninstall and race-safe writer remain unverified.
