# No-PTY staff bootstrap: review-only design / stop gate

Actual VPS a31623d owner account service is deployed, staff OFF. The existing
operator bootstrap c6e31da remains direct private owner /dev/tty only. The
existing authorized SSH key disallows PTY; this is intentional and unchanged.
No no-PTY bootstrap endpoint, command, credential or account is created here.

## Proposed option, not active

A user-run local Windows process may use the existing pinned host SSH -T
authenticated transport only with a separately reviewed fixed operator
entrypoint. Do not change SSH policy, allocate a forbidden PTY, create
alternative keys, enable forwarding, or invoke a dynamic remote command.
The existing privileged SSH identity is not narrowed merely by a client
command; the new fixed one-purpose server wrapper would still require explicit
manager authorization, exact release/DB/service UID and one-time admission,
and must be reviewed independently before use. Current actual wrapper remains
fail-closed on no-PTY. No actual terminal handoff or SSH operation in this
candidate.

User personally launches the reviewed local process in an unrecorded private
session. Password and confirmation are entered locally with hidden input
(fail closed if no echo control); no secret in arguments, environment,
PowerShell history, clipboard, logs or chat. The local process should display
the MFA enrollment QR in an in-memory GUI (no file, no raw terminal stdout),
and receive the six-digit authenticator confirmation locally. Cancel if
private screen/terminal cannot be ensured. No assistant tool should supervise
or capture the secret display.

The outer authenticated SSH stream is encrypted already; a second narrow
ephemeral message envelope is proposed to keep pipe/stdio capture ciphertext
only. Use standard ephemeral X25519/HKDF-SHA256/AES-GCM with directional keys
and transcript binding to fixed first-staff-owner operation, exact release,
one-use server challenge and bounded expiry. Outer pinned SSH identity is the
authentication prerequisite; this envelope is not a substitute for it.
Only four typed records: credentials, setup seed, authenticator confirmation,
fixed result state. No file paths, URLs, scripts, command names/arguments or
generic RPC. Fixed bounded frames, one attempt, exact order, authenticated
direction/sequence, no replay/retry, fail closed on tamper or expiry. The
existing operator core must validate the OTP before the one atomic first
owner insert, reject existing staff, never auto-enable routes; interruption
after commit requires read-only review, no blind retry or duplicate enrollment.

The accompanying test is an in-memory pair model, not an actual wire codec,
separate endpoint verifier, SSH transport, local GUI or production admission.
No real key/password/seed, real data, DB, process, network or secret output.

## Remaining gate / direct fallback

Until actual secure local input/QR, independently reviewed fixed server
entrypoint, root-manager supplied ephemeral environment, authenticated
one-time admission and private end-to-end stream acceptance are proven, do not
launch a no-PTY bootstrap on the VPS. The minimal supported fallback is the
owner's own direct private provider console for the existing VPS, personally
operated with no shared screen/capture/recording. Do not use shared browser
console if unreliable, and do not weaken the existing SSH PTY restriction.
Root separately stages the operator source/approved environment and verifies
the service is quiescent; owner runs the existing console-only utility, enters
a distinct password and adds the one-time TOTP secret to the authenticator in
that private session. If no such console is available, staff remains OFF and
we wait for a reviewed safe local path. No public activation.
