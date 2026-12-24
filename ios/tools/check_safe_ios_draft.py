"""Offline integrity/graph/build evidence checker for the isolated iOS draft.
No subprocesses, SDK calls, network, calendar access or app launches.
"""
import hashlib
import json
import plistlib
import re
import sys
from pathlib import Path, PurePosixPath


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def prepare(root, manifest_path, stage):
    root, stage = Path(root).resolve(), Path(stage)
    manifest = load(manifest_path)
    require(not stage.exists(), "staging directory already exists")
    verified = {}
    for name, digest in manifest["files"].items():
        rel = PurePosixPath(name)
        require(not rel.is_absolute() and ".." not in rel.parts, "invalid manifest path")
        item = root.joinpath(*rel.parts)
        require(item.is_file() and item.resolve().relative_to(root).as_posix() == name,
                "missing or redirected source: " + name)
        data = item.read_bytes()
        require(blob(data) == digest, "source hash mismatch: " + name)
        verified[name] = data
    # Stage only verified bytes, never legacy files or checkout caches.
    stage.mkdir(parents=True, exist_ok=False)
    for name, data in verified.items():
        dest = stage / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    print("Verified/staged", len(verified), "raw files from", manifest["source_commit"])


def check_graph(manifest_path, stage, package, json_path):
    packages = load(manifest_path)["packages"]
    stage = Path(stage).resolve()
    seen = set()

    def visit(node, expected):
        require(expected not in seen and expected in packages, "unexpected/repeated package")
        seen.add(expected)
        info = packages[expected]
        require(node.get("name") == expected and isinstance(node.get("path"), str),
                "package name/path evidence missing")
        require(Path(node["path"]).resolve() == (stage / info["path"]).resolve(), "non-staged dependency")
        children = node.get("dependencies")
        require(isinstance(children, list), "dependency graph evidence missing")
        require(sorted(x.get("name", "") for x in children) == sorted(info["dependencies"]),
                "unexpected dependency graph for " + expected)
        for child in children:
            visit(child, child["name"])
    visit(load(json_path), package)
    print("Exact local package graph:", package)


def check_project(json_path, mode):
    info = load(json_path)
    safe_schemes = {"CourtMobileWireValidation", "CourtPublicCore", "PersonalLanWireDraft",
                    "PersonalNoteCalendarDraft", "PersonalNoteCalendarEditorDraft",
                    "CourtPublicCore-Package", "PersonalLanWireDraft-Package",
                    "PersonalNoteCalendarDraft-Package", "PersonalNoteCalendarEditorDraft-Package"}
    target = "CourtMobileWireValidation" if mode == "validation" else "PersonalNoteCalendarEditorDraft"
    container = info.get("project") or info.get("workspace")
    require(isinstance(container, dict), "project/workspace list missing")
    schemes = container.get("schemes")
    require(isinstance(schemes, list) and target in schemes and set(schemes) <= safe_schemes,
            "unexpected/missing scheme")
    if mode == "validation":
        require(info.get("project", {}).get("targets") == [target], "unexpected app target")
    print("Safe scheme present:", target)


def check_settings(json_path, target):
    rows = load(json_path)
    selected = [x["buildSettings"] for x in rows if x.get("target") == target]
    require(len(selected) == 1, "target build-settings evidence missing or ambiguous")
    settings = selected[0]
    for key, value in {"PLATFORM_NAME": "iphonesimulator", "SUPPORTED_PLATFORMS": "iphonesimulator",
                       "CODE_SIGNING_ALLOWED": "NO", "CODE_SIGNING_REQUIRED": "NO"}.items():
        require(settings.get(key) == value, "unexpected setting: " + key)
    for key in ("CODE_SIGN_ENTITLEMENTS", "DEVELOPMENT_TEAM", "CODE_SIGN_IDENTITY"):
        require(not settings.get(key), "unexpected signing/team/entitlement setting: " + key)
    if target == "CourtMobileWireValidation":
        for key, value in {"PRODUCT_BUNDLE_IDENTIFIER": "ru.danchenko.courtmonitor.wirevalidation",
                           "SKIP_INSTALL": "YES", "GENERATE_INFOPLIST_FILE": "NO"}.items():
            require(settings.get(key) == value, "unexpected app setting: " + key)
        require(Path(settings.get("INFOPLIST_FILE", "")).name == "Validation-Info.plist",
                "unexpected Info.plist")
    print("Unsigned simulator-only settings:", target)


LEGACY_PATH = re.compile(r"(?:^|[\\/])(?:CourtCore|CourtMobile|CourtMobileCommercial|Store|PhoneMonitor|Telegram(?:Native|TDLib)?|Relay|PersonalReader|Wifi)(?:[.\\/_-]|$)", re.I)


def check_compiled(manifest_path, stage, derived, mode):
    stage, derived = Path(stage).resolve(), Path(derived).resolve()
    expected = {(stage / p).resolve() for p in load(manifest_path)["compile"][mode]["sources"]}
    lists = sorted(derived.rglob("*.SwiftFileList"))
    require(lists, "no SwiftFileList evidence; inspect build logs, do not claim passed")
    observed = set()
    for listing in lists:
        for line in listing.read_text(encoding="utf-8").splitlines():
            raw = line.strip().strip('"')
            if not raw:
                continue
            path = Path(raw)
            require(path.is_absolute() and path.suffix == ".swift", "unexpected compiler list entry")
            # No generated/extra source is assumed safe. Change reviewed
            # allowlist only after inspecting a concrete native build result.
            observed.add(path.resolve())
    require(observed == expected, "compiler membership differs from reviewed source allowlist")
    links = sorted(derived.rglob("*.LinkFileList"))
    if mode == "validation":
        require(links, "app link-file evidence missing")
    for listing in links:
        require(not LEGACY_PATH.search(listing.read_text(encoding="utf-8")),
                "legacy linkage marker")
    print("Exact compiled Swift source membership:", mode, len(observed))


def check_editor_symbols(log_path):
    text = Path(log_path).read_text(encoding="utf-8")
    require("PersonalNoteCalendarEditorDraft.PersonalNoteCalendarEditor.present(" in text,
            "iOS-only editor entry symbol missing (conditional may be empty)")
    print("Native editor entry symbol present")


def check_plist(app):
    app = Path(app)
    require((app / "CourtMobileWireValidation").is_file(), "missing simulator executable")
    with (app / "Info.plist").open("rb") as file:
        info = plistlib.load(file)
    require(info.get("CFBundleIdentifier") == "ru.danchenko.courtmonitor.wirevalidation", "wrong bundle ID")
    require(info.get("CFBundleSupportedPlatforms") == ["iPhoneSimulator"], "wrong built platform")
    require(info.get("NSAppTransportSecurity") == {"NSAllowsArbitraryLoads": False}, "unexpected ATS")
    forbidden = {"NSBonjourServices", "UIBackgroundModes", "BGTaskSchedulerPermittedIdentifiers",
                 "CFBundleURLTypes", "LSApplicationQueriesSchemes", "NSExtension"}
    require(not (forbidden & set(info)) and not any("UsageDescription" in x for x in info),
            "unexpected permission/background/URL handler")
    require(not any(p.name in {"_CodeSignature", "embedded.mobileprovision"} or p.suffix == ".entitlements"
                    for p in app.rglob("*")), "unexpected signing artifacts")
    print("Built validation plist: strict ATS, no permission/background/URL handler/signing artifacts")


def main():
    commands = {"prepare": prepare, "graph": check_graph, "project": check_project,
                "settings": check_settings, "compiled": check_compiled, "plist": check_plist,
                "editor-symbols": check_editor_symbols}
    try:
        require(len(sys.argv) > 1 and sys.argv[1] in commands, "unknown checker command")
        commands[sys.argv[1]](*sys.argv[2:])
    except (OSError, ValueError, TypeError, KeyError) as error:
        print("BLOCKED:", error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
