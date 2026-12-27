# Stable Windows installer URL: public extension, review only

**Source-only. Not approved for live execution or publication.** Owner selected
publication together with the verified installer, not an earlier website change.
The public link remains disabled in the landing candidate. No current
production configuration, account, private artifact or key was accessed.

## Existing contracts and the gap

- Public landing source `4877ec48ba31189a8d38b53b50cfd5bd44af1798`:
  `landing/deploy/nginx/https.conf` allowlists only fixed static files and
  defaults to 404, GET/HEAD, no listing, inherited security headers, default
  no-store for non-assets. Its historical test explicitly forbids aliases.
  This template is not the current live Nginx server configuration.
- The separate owner-private release contract and b65214 source plan already
  reserve `/commercial/windows-x64/installers/CourtMonitor-Commercial-Setup.exe`
  and exact versioned artifacts, paired with the signed manifest and ZIP,
  private owner ACL and rollback. Existing local source:
  `b65214-owner-private-release-plan-source-proof/release_plan.py`,
  `owner-private-release-contract-source-proof/README.md`. This remains
  authoritative for the owner-only pilot and is not changed here.
- The public extension is **only** the stable installer URL. It never routes
  a private staging file, signed manifest, update ZIP, owner account, generic
  distribution directory or personal release. The previous private route,
  if present, must not be duplicated: exactly one existing stable installer
  location may be replaced at an independently approved public cutover.
  The owner-only manifest/package/account ACLs remain unchanged. Public
  updater eligibility is a separate release decision, not provided by this file.

## Candidate semantics

`stable_public_installer.py` is a pure source contract; no actuator, no
Nginx execution, no filesystem mutation, no network. It takes independently
verified evidence and emits an inert exact location fragment. Default:
return no fragment; existing routing remains unchanged. It does not create
a new public route until the explicitly approved operation supplies all
review evidence.

- Exact selected commercial build (first possible public build b65215,
  not an approval of b65215). No b65213/b65214, unsigned or intermediary build.
- Same-generation source inventory, signed update-manifest and package
  evidence; native acceptance of installer/update preserving actual data;
  accepted trusted installer publisher verification; trial/registration
  ready; exact owner's public-release approval.
- Independently read back actual regular immutable file, full length and
  SHA256, from separate public-only root
  `/srv/courtmon-commercial-public/releases/b<build>/CourtMonitor-Commercial-Setup-b<build>.exe`.
  Never resolve via symlinks, never alias `/srv/courtmon-commercial-distribution`.
  Ownership/read-only permissions and trusted receipt authenticity are
  **external acceptance gates**, not proven by a Boolean or fixture.
- Only literal canonical HTTPS request path, without query/alternate path,
  GET/HEAD; no active download link in existing landing preview. No listing,
  no generic prefix, no proxy, no redirect, no directory exposure,
  no extra local add_header (preserve inherited security headers).
  Parent review must confirm ordinary public static access, no-store for
  alias, headers and unchanged sensitive ACLs. If otherwise, do not apply.
- No ranges, no ETag, no configured conditional 304 or open file cache on
  this stable alias; avoid partial cross-version resume and stale caching.
  Verify actual server headers/responses independently.
- One immutable generation per release, no overwrite. Pure compare-and-swap
  model rejects mismatched current config hash and non-forward publication.
  Rollback requires separately approved known retained prior generation, exact
  candidate/original hashes; default rollback removes new public location,
  not unrelated private locations. Keep historical immutable artifact until
  in-flight workers drain and retention is accepted. No claim that two
  independent requests can observe exactly the same worker generation during
  graceful reload.

## Future separately approved cutover acceptance

1. Confirm actual release evidence and owner authorization (including exact
   installer hash and generation), verify approved signed installer and
   signed manifest independently. Neither the fixture nor the previous
   private ZIP/signature proves the Windows installer publisher identity.
   The currently signed/unsigned candidate must not be assumed public.
2. Independently review actual active TLS configuration and private owner
   release fragment. Confirm public root has exactly one admitted immutable
   regular installer for this generation and no credentials, ZIP or private
   manifest. Readback SHA/length matches; root control, Nginx read-only,
   no symlinks checked on all path components.
3. Save exact original config and public landing hashes plus rollback plan;
   either insert the one exact public installer location if absent or replace
   precisely the one prior installer location. Never replace historical
   static template over live config; never add a duplicate location or change
   owner manifest/package/account routes, DNS, cert, headers or access
   restrictions. Verify effective config privately, no raw config/credential
   output; actual Nginx syntax check required. Activation is an operator
   action after owner approval, not this source.
4. Ordinary external verified HTTPS HEAD and full GET of stable alias:
   expected actual 200, exact length/SHA256, binary type, no-store and
   inherited security headers; no redirects to owner/private route. Verify
   GET/HEAD from external network with no owner session; unrelated paths,
   directory listing and private owner-only artifact routes still denied.
   Verify non-GET/HEAD refusal, no range/conditional or cached stale body,
   and current landing/account health. No verification by TLS bypass.
5. Only after route acceptance activate a normal same-origin link in the
   download section for that verified release; owner selected sections and
   installer together. Confirm external landing and link exact hash; mobile
   panning/nav and support inbox path still working. Address/inbound support
   confirmations remain separate owner gates. Do not link stale or unpublished
   artifacts. If activation fails, fail closed immediately; restore exact
   previous approved config and landing, or previously gated page if no
   approved public release existed. Keep all private and prior immutable
   artifacts intact. Repeat effective-config/HTTPS proof after rollback.

## Proof

Twelve offline synthetic Python fixture tests:
default off, exact alias only, GET/HEAD vs invalid, literal path,
stale build/admission checks, unsigned/publisher/native/trial/owner gates,
same-generation evidence, corrupt/staging file denial, parent ACL/header
review, existing route replacement, generation/rollback CAS and landing
remains link-free. Fixtures do not open executable files or actual keys.
No native Nginx or server test, no live publication, no live release evidence.
