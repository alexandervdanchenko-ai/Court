# Local diagnostic support before login

A commercial user who cannot log in or connect to the license service can still
prepare a bounded diagnostic file. This separate local format is
`courtmon-support-local/1` with `submitted:false`, version/build, coarse numeric OS
version, and explicitly selected allowlisted component/error/count. It contains
no account, installation ID, token, personal name, path, case, raw logs or
documents. Local preview formation does not read the account or database and
cannot send or request a mail ticket.

The exact preview appears before the user chooses the local JSON destination.
Cancel writes nothing. Save is explicit and atomic through QSaveFile. The
local file does not create an official support report number or send email.
Authenticated report consent, session binding, server body, ticket generation
and acknowledgement remain unchanged; a local preview cannot enter either
network submission path even if the UI consent checkbox is manipulated.

The support contact address remains unconfigured, and no contact or live
endpoint is invented. This is a local recovery file, not a bypass for the
authenticated support service.
