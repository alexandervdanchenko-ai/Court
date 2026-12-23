# Personal TEST: native synthetic IPC peer identity gate

Status: observation only, no TEST bootstrap, no install, no application IPC startup.

The prior ownership fixture reserves a protected first-instance pipe and proves server PID and descriptor. This increment adds a separate synthetic peer probe with a random reserved fixture namespace. It starts only a disposable local base Python process, never an existing process or a production pipe. There is no payload exchange or impersonation; the child uses identification-only SQOS and holds its own client handle until its private stdin closes.

Native checks:
- original first-instance, protected descriptor and server PID;
- child validates server PID on the actual client handle;
- server verifies connected client PID equals the known child, not an arbitrary observed process;
- holds a query/synchronize-only child process handle; checks it is live and its ID still matches;
- reads TokenUser SID, TokenSessionId and TokenStatistics AuthenticationId from both process tokens and compares them;
- checks pipe client session and PID again before accepting observation;
- closes owned handles; terminates only its own disposable child on bounded failure.
- returns booleans only. No raw SID, PID, path or token contents are returned.

Native Windows Python 3.12 fixture: five tests passed, including original exclusive named pipe fixture and actual cross-process client/server checks, and fail-closed synthetic mismatches (PID, SID, Windows session, authentication session and incomplete identity). The initial negative run identified that a virtual-environment launcher may spawn a different Python process: the actual client PID did not equal the intermediary Popen PID and the probe correctly refused it. Using the base interpreter directly provided the expected known child. No real user application, data, registry, named pipe or network operation was touched.

Remaining gates: native directory/handle-relative mutation containment, production IPC names and runtime integration, access denial for wrong-user/session peers, protocol-level authentication and revocation, actual connected process/image ownership and protected executable identity, crash/restart lifecycle, full native installer/update/rollback acceptance. This probe cannot establish those by itself. The compiled stable flag and hard-block TEST preflight are unchanged.
