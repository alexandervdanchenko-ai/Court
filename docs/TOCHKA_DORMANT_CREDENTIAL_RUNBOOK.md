# REVIEW ONLY: separate dormant Tochka API credential and one-shot diagnostic

Scope: source review, no deployment, no actual credentials or payment activation.
Baseline commercial candidate e30df0bcf96b270c81360fd36866df28e312514e; deployed-source reference e52903b0e0d1f6e5ebdf9dd29c011d256cf0dcb3; separate contract candidate dbedf5b9482f9e943ef8408ca991bdfc89529e81.

## Safety boundary

- Actual licensing-only service template runs as courtlic, binds 127.0.0.1:8000, reads /etc/courtlic/pilot.env, performs deploy_readiness.py before Gunicorn. No live service or filesystem inspection is claimed here. The exact e529/e30 preflight rejects WEBHOOK_SECRET and YOOKASSA_/ROBOKASSA_/PAYMENT_ credentials but did not reject TOCHKA_. This review patch adds TOCHKA_ to the blocked prefixes, with synthetic negative test. Do not copy it to the live VPS or restart it from this runbook.
- The separate dbedf5 contract uses urllib build_opener without an explicit ProxyHandler({}); its probe_cli prints full merchantId. Until independently reviewed and hardened, do not invoke that probe with live JWT. The separate tool below never reads env tokens, uses the fixed official API host/path, not a configurable host or HTTP proxy, does not follow redirects, and outputs only the HTTP status.
- Treat any JWT pasted into chats as exposed; owner should revoke/replace in the bank console and issue the least-privilege token that can perform the required read-only acquisition check. Do not place it in source, shell arguments, shell history, clipboard managers, logs, screenshots, service environment, installers or backups. This guide contains no real token.
- No current task permits a real payment, webhook registration, merchant configuration, test payment, public admin exposure, or change to the running pilot.

## Upon separately authorized, verified SSH availability

1. Confirm the VPS hostname through the previously verified pinned SSH connection (StrictHostKeyChecking=yes, BatchMode, explicit pinned known_hosts and exact existing key; do not print/decode any credential). Use a trusted owner-operated terminal without screen/session/input recording and with ordinary system CA trust. If connection/host verification fails, stop. The last scoped SSH attempt timed out at port 22 before authentication; no API request was made.
2. Transfer ONLY reviewed server/deploy/tochka_dormant_probe.py, compare the exact source hash, place a root-owned ordinary script in /root with 0700, no symlinks. No service modifications. Ensure /etc and /root are root-protected and the script is invoked using the system Python. The script will accept input directly from a terminal's stdin with echo off, not a command argument or shell variable. Do not use shell here-documents, echo, printf, a token-bearing command or piped chat copy.
3. Owner runs the following only after permission for provisioning and token rotation: 

    /usr/bin/python3 -I -S /root/tochka_dormant_probe.py provision

   Input is accepted only from a TTY, hidden, single-line JWT syntax checked. Root-only /etc/courtlic-tochka-pending directory 0700 and token file 0600, regular single-link root:root, O_NOFOLLOW + O_EXCL, fsync, no overwrite. The credential remains dormant, outside /etc/courtlic/pilot.env. If an existing token or path fails checks, stop; do not modify it or change rights blindly. For rotation use a separate reviewed procedure; this tool will never overwrite.
4. Only after explicit authorization of the authenticated read-only diagnostic, owner runs once:

    /usr/bin/python3 -I -S /root/tochka_dormant_probe.py probe

   Strict direct HTTPS to enter.tochka.com:443, TLS client hostname verification, explicit Ubuntu CA bundle, TLS >=1.2, 8-second socket timeout and 20-second overall deadline. Method GET /uapi/acquiring/v1.0/retailers; bearer header from dormant file, no query/body, no proxy, redirect, retry, or response-body read. Only RETAILERS_HTTP=<status> / FAILED_CLOSED is emitted. No merchant IDs, customer data, token, endpoint response, or raw exception will be printed.

Interpretation: HTTP 200 confirms this credential reached the endpoint, not that any particular merchant supports SBP or fiscalization. 401/403 means credential/scope or provider authorization must be checked with owner; 3xx, 429, 5xx, TLS or timeout stop, without a second attempt. An independently reviewed exact-schema and masked capability probe is required before assuming REG/active, SBP and receipt readiness. No payment or license issuance becomes active.

## Before any real integration

Confirm approved merchant account and exact eligible retailer in separate authorized read-only capability review, with verified bank docs, seller's tax/fiscal scheme and user acceptance. Use actual independently verified GET status correlated with a pre-existing, immutable local order, exact provider/seller/retailer/amount/currency/payment type and idempotent transaction/fiscal proof. No payment routes in licensing-only pilot. Future approved payment service should receive a least-privilege credential in a distinct restricted systemd credential boundary (prefer LoadCredential / root-managed file and service-specific IAM), not a broad environment inherited by the current pilot. Do not move or expose this dormant secret merely because an HTTP 200 occurred.

Test constraints: synthetic mock only, no network/real filesystem modifications. Windows test stubs Linux-only modules; native POSIX TTY and write operation have not run. No deployment, token provisioning, actual provider request, installation or activation was performed.
