"""Source-only, inert preflight contracts. No SSH, nginx, executable, filesystem
mutation, network, or activation functionality. Inputs are synthetic or separately
reviewed byte strings. Do not treat successful validation as publication approval.
"""
import hashlib
import hmac
import json
import re

HEX64=re.compile(r"[0-9a-f]{64}\Z")
MARKER=re.compile(r"cm-owner-manifest-[0-9a-f]{16}\Z")
PREFIX="/commercial/windows-x64"
MANIFEST=PREFIX+"/updates/manifest-v2.json"
LATEST_EXE=PREFIX+"/installers/CourtMonitor-Commercial-Setup.exe"

def digest(data):
    return hashlib.sha256(data).hexdigest()

def exact_int(value):
    return type(value) is int and value > 0

def check_hash(value):
    if type(value) is not str or HEX64.fullmatch(value) is None:
        raise ValueError("invalid digest")
    return value

def equal_hash(left,right):
    return hmac.compare_digest(check_hash(left),check_hash(right))

def encode(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")

def strict_pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out: raise ValueError("duplicate key")
        out[k]=v
    return out

def decode(raw, *, canonical=True):
    if type(raw) is not bytes or not 1<=len(raw)<=8192:
        raise ValueError("invalid payload")
    def invalid_constant(_):
        raise ValueError("invalid constant")
    obj=json.loads(raw.decode("ascii"),object_pairs_hook=strict_pairs,parse_constant=invalid_constant)
    if canonical and encode(obj)!=raw: raise ValueError("noncanonical payload")
    return obj

def diagnostic_plan(marker, manifest_sha256):
    if type(marker) is not str or MARKER.fullmatch(marker) is None: raise ValueError("marker")
    return {"schema":1,"operation":"one_manifest_diagnostic_only",
            "marker":marker,"route":MANIFEST,"artifact_sha256":check_hash(manifest_sha256),
            "artifact_role":"existing_hidden_manifest",
            "acl":"existing_verified_owner_only","methods":["GET","HEAD"],
            "stable_promotion":False,"other_routes":False,"rollback_required":True}

def receive_diagnostic(raw, independently_approved_sha256, expected_marker):
    # The digest and marker must be obtained from the independently approved plan,
    # never recomputed from received data or passed together by an untrusted sender.
    if not equal_hash(digest(raw),independently_approved_sha256):
        raise ValueError("payload digest mismatch")
    obj=decode(raw)
    if type(obj) is not dict or obj!=diagnostic_plan(expected_marker,obj.get("artifact_sha256")):
        raise ValueError("scope mismatch")
    if type(obj.get("schema")) is not int or any(type(obj[k]) is not bool for k in ("stable_promotion","other_routes","rollback_required")):
        raise ValueError("type mismatch")
    return {"state":"validated_not_executed","sha256":digest(raw),"marker":expected_marker,"route_count":1}

def confirm_readback(receipt, independent_sha256, expected_marker):
    expected={"state":"validated_not_executed","sha256":check_hash(independent_sha256),"marker":expected_marker,"route_count":1}
    if type(receipt) is not dict or receipt!=expected or type(receipt.get("route_count")) is not int:
        raise ValueError("readback mismatch")
    return "reviewed_scope_only_no_execution"

def release_routes(build, verified_payload, independently_approved_manifest_sha256,
                   manifest_bytes, package_sha256, package_size, installer_receipt):
    # Caller must independently check actual manifest signature against pinned
    # Ed25519 public key, and provide manifest payload extracted from those exact
    # bytes. This helper checks consistency, NOT the signature or publisher.
    if not exact_int(build):raise ValueError("build")
    if not equal_hash(digest(manifest_bytes),independently_approved_manifest_sha256):
        raise ValueError("manifest digest")
    envelope=decode(manifest_bytes,canonical=False)
    if set(envelope)!={"payload","signature"} or envelope["payload"]!=verified_payload:
        raise ValueError("payload linkage")
    p=verified_payload
    if type(p) is not dict or p.get("format")!="courtmon-update/2" or p.get("channel")!="commercial-windows-x64":
        raise ValueError("channel")
    if not exact_int(p.get("build")) or p["build"]!=build or set(p.get("assets",{}))!={"package"}:
        raise ValueError("manifest build/assets")
    web_package=f"{PREFIX}/packages/b{build}/CourtMonitor-commercial-win64.zip"
    package=p["assets"]["package"]
    if package!={"url":"https://courtmonitor.ru"+web_package,"size":package_size,"sha256":check_hash(package_sha256)} or not exact_int(package_size) or not exact_int(package.get("size")):
        raise ValueError("package identity")
    if type(installer_receipt) is not dict or set(installer_receipt)!={"build","sha256","size","source_tree_sha256","approval_scope"}:
        raise ValueError("installer receipt")
    if not exact_int(installer_receipt["build"]) or installer_receipt["build"]!=build or not exact_int(installer_receipt["size"]):
        raise ValueError("installer build/size")
    check_hash(installer_receipt["sha256"]);check_hash(installer_receipt["source_tree_sha256"])
    if installer_receipt["approval_scope"]!="owner_private_only":
        raise ValueError("publication scope")
    immutable=f"releases/b{build}"
    return {"build":build,"acl":"owner_private_only","atomic_unit":"one_reviewed_config_generation",
            "routes":{MANIFEST:f"{immutable}/manifest-v2.json",
                      LATEST_EXE:f"{immutable}/CourtMonitor-Commercial-Setup-b{build}.exe",
                      web_package:f"{immutable}/CourtMonitor-commercial-win64.zip"},
            "manifest_sha256":independently_approved_manifest_sha256,"package_sha256":package_sha256,
            "installer_sha256":installer_receipt["sha256"],"activate":False}

