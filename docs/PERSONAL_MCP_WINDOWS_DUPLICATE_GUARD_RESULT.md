# Windows duplicate guard: one native max2 diagnostic passed

Scope: test-only source, no product changes. The main max1 named-pipe gate
remains BLOCKED; the separate diagnostic is not end-to-end pipe acceptance.

## Native results

- Prior max1 gate (local tree 6d305ac0590ae83b1ee437adb427ab26579a6b5d):
  protected single-logon DACL/remote-reject/max1 readbacks passed.
  Same-name duplicate had no valid handle, but exact documented error 5 was
  not observed; actual other numeric code was not recorded. Stopped before
  any child or challenge, 1 failed, 0 child starts. No retry.
- Separate max2 diagnostic (exact tested tree
  05aaa4b2daa2763b77357bd052adaddf5fd6e80b, raw 545 files; inventory SHA-256
  8abedee77169c69a95090bfbe737fcc01813412cde67d022f30fb2be905ddb04):
  one explicitly authorized test, 1 passed in 0.85 seconds. Fresh own local
  name; same protected single-logon DACL and remote-reject/max2 readbacks.
  Both calls requested FIRST_PIPE_INSTANCE. Immediate duplicate result was
  exactly INVALID_HANDLE_VALUE / ERROR_ACCESS_DENIED (5); own endpoint
  closed. No client, child, socket, subprocess or termination attempt.
  Source inventory exact before/after. No identifiers printed.

Microsoft documents FIRST_PIPE_INSTANCE duplicate error 5 and a separate
maximum instance count, but not precedence when max1 is exhausted. This
result establishes the flag's behavior only for the separate max2 diagnostic,
not the cause of the earlier unrecorded max1 error. The main max1 gate still
requires exact failure/error5 and has not been rerun or weakened.

The adjacent full named-pipe challenge and cancellation tests are
**unverified**, included only as test evidence/design. Do not execute them
against any existing or user process, or use these fixtures as production
code. No remote client test, named-pipe client identity/challenge, mapped image,
complete inventory or global exit/activation proof is claimed.
