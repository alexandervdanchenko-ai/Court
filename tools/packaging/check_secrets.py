"""Small fail-closed release gate; never print matched credential bytes.

Source scan covers every tracked blob plus generated client config. Artifact
scan covers files in the assembled version tree (including embedded raw files),
not all possible encrypted/compressed bytecode or Git history. Do not treat
it as proof that no secrets exist; add human review and a history scan.
"""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys

RULES = {
    "GitHub token": rb"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{30,255}|github_pat_[A-Za-z0-9_]{40,255})",
    "Anthropic key": rb"(?<![A-Za-z0-9_])sk-ant-[A-Za-z0-9_-]{30,255}",
    "OpenAI-style key": rb"(?<![A-Za-z0-9_])sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,255}",
    "Telegram token": rb"(?<![0-9])[0-9]{8,12}:[A-Za-z0-9_-]{35,60}",
    "private PEM": rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    "AWS access key": rb"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}",
}
PATTERNS = {k: re.compile(v) for k,v in RULES.items()}
FIXTURE_TOKEN = "3ece9adfddc459f79a779d2a7e060db94c45c76cec27896fca61fdce7ec9efd2"
TEST_ALLOWED = {"tests/test_services.py", "tests/test_actionlog.py"}
DEV_KEY_PATH = "server/keys/dev_ed25519_private.pem"
DEV_KEY_HASH = "ec83c956ded6ed20c16524011fd5327f6a42b4948e1fda6253bd8b4a58fc1eb2"
BLOCK = 1024 * 1024
OVERLAP = 512

# Narrow integrity exception for four byte-identical Windows vendor binaries
# from the official PySide6-Essentials 6.8.1 x64 wheel. See
# docs/VENDOR_SECRET_SCAN_EXCEPTIONS.md for provenance. A changed binary at
# any listed path must be reviewed, even if it no longer trips the regex.
ARTIFACT_VENDOR_RULES = {
    "_internal/PySide6/Qt6Network.dll": ("private PEM", "255afbda383e789353687ba608da9a3d887cd04f5544a3438a7bbbc1b412a08b"),
    "_internal/PySide6/Qt6Widgets.dll": ("Telegram token", "45fd95ff9aff6ebc286cc7e7349e7e6104225914e39d3990ca952fc0169f4bf2"),
    "_internal/PySide6/plugins/tls/qopensslbackend.dll": ("private PEM", "5e6c53da3115d719e100b25b22e5d0d315adcfff04ef6da844decf318e0d27bb"),
    "_internal/PySide6/plugins/tls/qschannelbackend.dll": ("private PEM", "920416ef047f980a75a2f5ebe5740c6e9e8e52ee81b1f65e2ff2d392e7a2d46a"),
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def inspect(path, relative, *, source):
    if path.is_symlink() or not path.is_file():
        return {"non-regular file"}
    findings=set()
    vendor = ARTIFACT_VENDOR_RULES.get(relative) if not source else None
    vendor_digest = hashlib.sha256() if vendor is not None else None
    # Full content hash is the exception, not the filename or PEM header.
    dev_ok=(source and relative==DEV_KEY_PATH and path.stat().st_size<16384
            and sha(path.read_bytes().replace(b"\r\n",b"\n"))==DEV_KEY_HASH)
    with path.open("rb") as f:
        previous=b""
        while True:
            block=f.read(BLOCK)
            if not block:
                break
            # Hash exactly the same bytes scanned, not a second file read.
            if vendor_digest is not None:
                vendor_digest.update(block)
            buf=previous+block
            prefilter = {"GitHub token": (b"gh", b"github_pat_"), "Anthropic key": (b"sk-ant-",),
                         "OpenAI-style key": (b"sk-",), "Telegram token": (b":",),
                         "private PEM": (b"PRIVATE KEY-----",), "AWS access key": (b"AKIA", b"ASIA")}
            for name,pattern in PATTERNS.items():
                if not any(prefix in buf for prefix in prefilter[name]):
                    continue
                for m in pattern.finditer(buf):
                    if name=="private PEM" and dev_ok:
                        continue
                    if source and relative in TEST_ALLOWED and name=="Telegram token" and sha(m.group())==FIXTURE_TOKEN:
                        continue
                    findings.add(name)
            previous=buf[-OVERLAP:]
    if vendor is not None:
        expected_rule, expected_digest = vendor
        if vendor_digest.hexdigest() == expected_digest:
            # Do not suppress any other finding, and never skip scanning.
            findings.discard(expected_rule)
        else:
            findings.add("vendor binary hash mismatch")
    return findings


def tracked(root):
    result=subprocess.run(["git","-C",str(root),"ls-files","-z"],capture_output=True,check=True)
    names=[x.decode("utf-8","strict") for x in result.stdout.split(b"\0") if x]
    generated=root/"courtmon"/"_build.py"
    if generated.exists() and "courtmon/_build.py" not in names:
        names.append("courtmon/_build.py")
    return [root/name for name in names]


def check(root, paths, source):
    count=0;bad=0
    for path in paths:
        relative=path.relative_to(root).as_posix()
        try:
            findings=inspect(path,relative,source=source)
        except OSError:
            findings={"read failed"}
        count+=1
        if findings:
            bad+=1
            print(f"BLOCK: {relative}: {', '.join(sorted(findings))}")
    print(f"Scanned {count} files; {bad} blocked. No matched values printed.")
    return bad


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--artifact", type=Path)
    args=parser.parse_args()
    try:
        if args.artifact:
            root=args.artifact.resolve(strict=True)
            if not root.is_dir():
                raise OSError()
            paths=[p for p in root.rglob("*") if not p.is_dir() or p.is_symlink()]
            if not paths:
                raise OSError()
            return bool(check(root,paths,False))
        root=args.root.resolve(strict=True)
        return bool(check(root,tracked(root),True))
    except (OSError,ValueError,subprocess.CalledProcessError):
        print("BLOCK: secret scan could not enumerate or read files.",file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())
