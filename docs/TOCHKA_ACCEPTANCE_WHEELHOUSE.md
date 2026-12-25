# Official hash-pinned Ubuntu 24.04 acceptance wheelhouse

For the isolated source acceptance package from be7be632baad0a8ecdb4ae5a46ce3bc4155c7484 (source authority 7d72ee9b).
This is an **acceptance-only dependency layer**, not a production payment
service, updater or VPS change. Exactly the 15 pre-approved versions; no
new dependency or version selection. Target CPython 3.12 Linux x86_64,
Ubuntu 24.04 glibc 2.39. ABI match verified against compatible tags:
cp311-abi3 manylinux_2_34_x86_64 for cryptography, cp312 wheels for
MarkupSafe/cffi/charset-normalizer, py3-none-any for the rest. No musl,
ARM, free-threaded or Windows wheel. No source distributions/builds.

## Verification chain

- Independently checked every selected SHA-256 and exact filename on
  official PyPI version release pages/JSON (all 15 links in the
  manifest), then required byte-exact match to that known hash in
  official per-version JSON and downloaded files.pythonhosted.org wheel.
- Direct DNS was unavailable. The configured approved HTTPS proxy
  succeeded with default TLS certificate verification, minimum TLS1.2,
  exact official hosts/URLs and redirects refused. No trusted-host,
  certificate bypass, alternate package source or upload.
- All 15 wheels verified, aggregate wheel bytes 6,344,013. Filename,
  size, SHA-256, metadata Name/version, requires-python, ABI tags,
  active dependency closure and every wheel RECORD file SHA-256
  verified (460 file entries including RECORD; no path traversal,
  symlink or .pth files). No yanked artifacts; no installer/source build
  or package postinstall script was executed. PyPI checksums and HTTPS
  are source/integrity proof, not an independent code-security or
  Sigstore attestation audit.
- Fresh isolated venv created without pip, using preinstalled pip 26.3
  offline, binary-only, no dependencies/resolution, require-hashes,
  no compile. The test runner blocked sockets and subprocesses except
  read-only OS-description commands lsb_release -a / uname -rs.
  Initial installer guard blocked lsb_release before installation;
  targeted allowance for those read-only OS commands enabled success.
  Exactly 15 installed distributions (zero unpinned), 479 installed
  RECORD hashed files verified, all under the fixture venv.
- Actual unprivileged Linux Debian 13/x86_64/CPython 3.12.16: latest
  acceptance runner with freshly installed wheels rejected synthetic
  credential marker, actual Flask buyer fixture did not credit,
  actual loopback health start and stop succeeded, 17/17 independent
  offline adapter/wiring checks succeeded. Native Ubuntu execution
  not claimed. No bank, real JWT, payment, real DB, actual VPS,
  user disk D:, main or CI touched.

## Transfer & verify before an authorized isolated Ubuntu acceptance

Transfer only the checksum-identified wheelhouse archive and its
SHA256SUMS sidecar next to the independently verified source archive
courtmonitor-tochka-acceptance-7d72.tar.gz
(source SHA-256 561b0c0681850cd733c51a1bf5fda615b9508932ba838c3522f5da6a983e2177).
Use a new unprivileged sandbox account/directory; never install into
active FirstVDS licensing e52903b, existing /opt/courtlic or system Python.
No service unit enablement, Nginx routing or credentials during acceptance.

```sh
umask 077
sha256sum --strict -c courtmonitor-tochka-wheelhouse-ubuntu24.tar.gz.sha256
mkdir courtmonitor-tochka-wheelhouse-ubuntu24
tar -xzf courtmonitor-tochka-wheelhouse-ubuntu24.tar.gz \
  -C courtmonitor-tochka-wheelhouse-ubuntu24
cd courtmonitor-tochka-wheelhouse-ubuntu24
(cd wheels && sha256sum --strict -c SHA256SUMS)
python3.12 -I -S - <<'PY'
from pathlib import Path
import hashlib, json
root = Path.cwd()
m = json.loads((root / "wheelhouse-manifest.json").read_text())
assert m["wheel_count"] == 15
wanted = {x["filename"] for x in m["wheels"]}
assert {p.name for p in (root/"wheels").iterdir()} == wanted | {"SHA256SUMS"}
for x in m["wheels"]:
    p = root/"wheels"/x["filename"]
    assert p.is_file() and not p.is_symlink() and x["filename"].endswith(".whl")
    b = p.read_bytes()
    assert len(b) == x["bytes"] and hashlib.sha256(b).hexdigest() == x["sha256"]
print("WHEELHOUSE_VERIFIED", len(wanted))
PY
# Existing source package already extracted and source manifest verified.
# Ordinary OS-provided pip is installer-only; use --without-pip plus
# trusted system pip --python if requiring exactly 15 target distributions.
python3.12 -m venv --without-pip .venv
env -i PATH=/usr/bin:/bin PIP_CONFIG_FILE=/dev/null \
  python3.12 -m pip --isolated --disable-pip-version-check --python "$PWD/.venv/bin/python" \
  install --no-index --no-deps --only-binary=:all: --require-hashes --no-compile \
  --find-links "$PWD/wheels" -r requirements-hashed.lock
# SOURCE_ACCEPTANCE is the verified, extracted source package directory.
timeout --signal=TERM --kill-after=3s 30s \
  env -i PATH=/usr/bin:/bin "$PWD/.venv/bin/python" -I -B \
  "$SOURCE_ACCEPTANCE/server/deploy/tochka_acceptance_runner.py" --synthetic-start-stop
```

If offline installer bootstrap, architecture, glibc, any exact wheel or
hash is wrong/missing, stop; no fallback to online index, sdist, newer
version, alternate architecture or disabling TLS. Only actual authorized
Ubuntu sandbox success closes this dependency gate. This does not close
bank fiscal receipt, worker/production authority or controlled payment
acceptance requirements. The wheelhouse contains no real payer data,
service token, bank credentials or runtime databases and is never
installed on the actual VPS without separate approval.
