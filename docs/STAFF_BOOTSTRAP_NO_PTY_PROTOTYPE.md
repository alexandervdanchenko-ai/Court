# No-PTY owner bootstrap prototype — synthetic only

This child of the review-only contract contains a minimal in-memory two-peer
prototype and a Windows Qt owner-input fixture. No live SSH invocation, public
listener, manager key, server wrapper installation, DB or real MFA exists.
The currently deployed a31623d staff flag remains OFF. The actual operator
bootstrap still requires a private direct /dev/tty.

The synthetic manager issues a signed, bounded one-use ticket binding the
fixed first-staff-owner operation, exact a31623d release, fixed commercial DB,
existing issuer **public** pin, staff-off, both ephemeral public keys and
expiry. Two independent encrypted peers enforce the four typed messages.
The fixture wrapper only sets a boolean on matching synthetic OTP; it never
imports or invokes the real bootstrap. The local Qt fixture masks passwords
and OTP, requires an explicit private-session choice, displays only an
in-memory QR rather than raw seed text, clears inputs/QR on cancel or confirm,
and exchanges only encrypted records via injected in-memory function.

This is not a secure live manager admission. The current authorized SSH key
permits more than a single command and denies PTY; an owner-specific,
one-time protected manager authorization and fixed wrapper are not deployed.
A client command alone does not establish that authority. No implementation
constructs or launches an SSH process here. The future local process may use
only the existing pinned host SSH -T transport with no forwarding or shell
interpolation, fixed reviewed one-purpose command and private manager
admission; actual independently reviewed secure transport acceptance is
required before activation. Do not relax SSH restrictions or bypass the
existing direct-console gate.

Practical fallback remains the owner's private direct provider console.
Root stages the already reviewed one-purpose TTY bootstrap and protected
env only after separate authorization and quiescence. Owner enters distinct
password and TOTP personally, in a private unrecorded console. If unavailable,
wait; do not activate staff or invent alternate credentials.
