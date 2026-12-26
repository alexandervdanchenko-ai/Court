# Native-first commercial enrollment: release gate (review only)

The Windows client already performs native registration/reset through the
same pinned HTTPS account API as the optional website. No web navigation is
necessary. The emailed confirmation token is a 43-character opaque one-time
value, not a six-digit PIN; it can be pasted directly or as the exact
trusted confirmation link. Explicit normal desktop sign-in follows successful
confirmation; only the signed, device-bound lease unlocks the product.
The trial starts at committed verified-email registration, lasts seven days,
and cannot restart on browser sign-in, a repeat register request, or a new PC.

This source-only candidate changes the email's guidance to native first and
tests the existing client and server using a synthetic in-process backend.
It does not open commercial registration. The actual closed account stage
still admits only the approved owner invitation, once; no ordinary public
registration or new payment route is enabled.

Before opening ordinary registration, approve actual seller/offer/PD terms
with responsible human review. Keep an unambiguous, accessible offer link
(version/hash) and data-processing notice/required consents with no default
opt-in, separately from optional marketing consent. The client and website
must use the same authoritative current-version policy; a local checkbox or
untrusted header is not evidence. Server acceptance should be explicit and
bound to the verified account, relevant document version, timestamp and
challenge, atomically at confirmed registration, with idempotent retry and
no trial reset. No acceptance or fields are fabricated here. Keep the
existing ordinary-registration default-deny stage until that workflow and
reviewed legal text, mail delivery, abuse controls and admission have passed
the actual authorized release review. Payment remains separately gated.
