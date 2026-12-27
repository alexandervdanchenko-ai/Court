"""Read-only, source-only commercial Android release metadata admission.

No signing, installation, network, SDK invocation or private key access. Reuse
the existing personal gate's public APK identity structure; commercial release
acceptance stays independently scoped. Callers must supply independently
verified facts, not self-asserted JSON as proof.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from xml.etree import ElementTree as ET
from verify_personal_update import Identity, DIGEST, MAX_VERSION_CODE

PACKAGE = "ru.danchenko.courtmonitor"
ORIGIN = "https://courtmonitor.ru"
LAUNCHER = PACKAGE + ".MainActivity"
PROFILE_RECEIVER = "androidx.profileinstaller.ProfileInstallReceiver"
PROFILE_PERMISSION = "android.permission.DUMP"
PROFILE_ACTIONS = tuple(sorted(
    "androidx.profileinstaller.action." + action for action in
    ("INSTALL_PROFILE", "SKIP_FILE", "SAVE_PROFILE", "BENCHMARK_OPERATION")
))
EXPECTED_EXPORTS = frozenset((LAUNCHER, PROFILE_RECEIVER))
PERSONAL_PACKAGE = PACKAGE + ".personal"
PREVIEW_PACKAGE = PACKAGE + ".agendapreview"
NAME = re.compile(r"[0-9]+[.][0-9]+[.][0-9]+(?:-commercial)?")
COMMIT = re.compile(r"[0-9a-f]{40}")
SYMBOL = re.compile(r"[A-Za-z_$][A-Za-z0-9_$.]*")
INTERNET = "android.permission.INTERNET"
# Full file access, SMS, contacts, call logs, accessibility/install privileges,
# location and device identifier access are not justified by this product.
FORBIDDEN = frozenset({
    "android.permission.MANAGE_EXTERNAL_STORAGE", "android.permission.READ_EXTERNAL_STORAGE",
    "android.permission.WRITE_EXTERNAL_STORAGE", "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_MEDIA_VIDEO", "android.permission.READ_MEDIA_AUDIO",
    "android.permission.READ_CONTACTS", "android.permission.WRITE_CONTACTS",
    "android.permission.READ_SMS", "android.permission.RECEIVE_SMS",
    "android.permission.SEND_SMS", "android.permission.READ_CALL_LOG",
    "android.permission.WRITE_CALL_LOG", "android.permission.READ_PHONE_STATE",
    "android.permission.ACCESS_FINE_LOCATION", "android.permission.ACCESS_COARSE_LOCATION",
    "android.permission.ACCESS_BACKGROUND_LOCATION", "android.permission.BIND_ACCESSIBILITY_SERVICE",
    "android.permission.REQUEST_INSTALL_PACKAGES", "android.permission.SYSTEM_ALERT_WINDOW",
    "android.permission.READ_PHONE_NUMBERS", "android.permission.QUERY_ALL_PACKAGES",
})

@dataclass(frozen=True)
class ExportedReceiver:
    """Explicit decoded manifest evidence, not proof of APK authenticity."""
    name: str
    permission: str
    enabled: bool
    direct_boot_aware: bool
    actions: tuple[str, ...]


EXPECTED_RECEIVER = ExportedReceiver(
    PROFILE_RECEIVER, PROFILE_PERMISSION, True, False, PROFILE_ACTIONS
)
_ANDROID = "{http://schemas.android.com/apk/res/android}"
_COMPONENTS = frozenset(("activity", "activity-alias", "service", "receiver", "provider"))


def manifest_export_evidence(xml: bytes) -> tuple[tuple[str, ...], tuple[ExportedReceiver, ...]]:
    """Extract explicit component names and receiver facts from decoded SDK XML.

    This is only an evidence adapter; the caller must independently verify
    that the XML originated from the exact distribution APK. A build's merged
    manifest can be checked before assembly but is not an APK acceptance.
    """
    if (type(xml) is not bytes or not 0 < len(xml) <= 128 * 1024
            or b"\x00" in xml or b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper()):
        raise ValueError("manifest must be bounded decoded XML without DTD")
    try:
        root = ET.fromstring(xml.decode("utf-8"))
    except (UnicodeDecodeError, ET.ParseError) as exc:
        raise ValueError("malformed decoded manifest") from exc
    apps = root.findall("application")
    if root.tag != "manifest" or root.get("package") != PACKAGE or len(apps) != 1:
        raise ValueError("wrong or ambiguous manifest application")

    def explicit_bool(node, name):
        raw = node.get(_ANDROID + name)
        if raw not in ("true", "false"):
            raise ValueError("ambiguous component " + name)
        return raw == "true"

    names, receivers, seen = [], [], set()
    for node in apps[0]:
        if node.tag not in _COMPONENTS:
            continue
        name = node.get(_ANDROID + "name", "")
        if not SYMBOL.fullmatch(name) or name in seen:
            raise ValueError("invalid or duplicate component name")
        seen.add(name)
        if not explicit_bool(node, "exported"):
            continue
        names.append(name)
        if node.tag != "receiver":
            continue
        # The reviewed dependency receiver has only these attributes and
        # one action per filter, never data, categories or other children.
        expected_attrs = {_ANDROID + key for key in
                          ("name", "exported", "enabled", "directBootAware", "permission")}
        if set(node.attrib) != expected_attrs:
            raise ValueError("unexpected or incomplete exported receiver attributes")
        actions = []
        for filt in node:
            if filt.tag != "intent-filter" or filt.attrib or len(filt) != 1:
                raise ValueError("unexpected exported receiver intent filter")
            action = filt[0]
            action_name = action.get(_ANDROID + "name", "")
            if (action.tag != "action" or set(action.attrib) != {_ANDROID + "name"}
                    or len(action) or not SYMBOL.fullmatch(action_name)):
                raise ValueError("invalid exported receiver action")
            actions.append(action_name)
        if not actions or len(set(actions)) != len(actions):
            raise ValueError("missing or duplicate exported receiver actions")
        permission = node.get(_ANDROID + "permission", "")
        if not SYMBOL.fullmatch(permission):
            raise ValueError("invalid exported receiver permission")
        receivers.append(ExportedReceiver(name, permission, explicit_bool(node, "enabled"),
                                           explicit_bool(node, "directBootAware"),
                                           tuple(sorted(actions))))
    return tuple(sorted(names)), tuple(sorted(receivers, key=lambda receiver: receiver.name))


def _reviewed_receiver(values):
    return (type(values) is tuple and len(values) == 1
            and type(values[0]) is ExportedReceiver
            and type(values[0].name) is str and type(values[0].permission) is str
            and type(values[0].enabled) is bool
            and type(values[0].direct_boot_aware) is bool
            and type(values[0].actions) is tuple
            and all(type(action) is str for action in values[0].actions)
            and values[0] == EXPECTED_RECEIVER)


@dataclass(frozen=True)
class ReleaseReview:
    """Exact owner-reviewed release envelope, public evidence only.

    The signer digest is the actual distribution APK certificate, not the
    Android Keystore device-authentication key, Windows key or Play upload key.
    No baseline is fabricated for the first commercial release.
    """
    source_commit: str
    inventory_sha256: str
    version_code: int
    version_name: str
    apk_sha256: str
    signer_sha256: str
    signer_authorized_for_commercial: bool
    first_commercial_release: bool
    previous_delivered: Identity | None
    reviewed_permissions: tuple[str, ...]
    reviewed_exported_components: tuple[str, ...]
    reviewed_exported_receivers: tuple[ExportedReceiver, ...]
    release_authorized: bool
    integrated_source_accepted: bool
    production_reader_accepted: bool
    device_install_update_accepted: bool

@dataclass(frozen=True)
class ApkFacts:
    """Observed compiled APK facts, independently checked with SDK tools.

    Merged manifest and compiled feature identity are separate from basic
    aapt2 badging; an apk file name or Gradle task exit is not sufficient.
    """
    identity: Identity
    source_commit: str
    inventory_sha256: str
    variant: str
    debuggable: bool
    test_only: bool
    backup_allowed: bool
    cleartext_allowed: bool
    min_sdk: int
    target_sdk: int
    launcher_activities: tuple[str, ...]
    permissions: tuple[str, ...]
    exported_components: tuple[str, ...]
    exported_receivers: tuple[ExportedReceiver, ...]
    reader_enabled: bool
    reader_origin: str
    signature_verified: bool
    debug_cert: bool


def _digest(s):
    return type(s) is str and DIGEST.fullmatch(s) is not None


def _version(code, name):
    return (type(code) is int and 1 <= code <= MAX_VERSION_CODE
            and type(name) is str and NAME.fullmatch(name) is not None)


def _identity(identity):
    return (type(identity) is Identity and identity.package == PACKAGE
            and _version(identity.code, identity.name) and _digest(identity.sha256)
            and type(identity.signer_sha256s) is tuple and len(identity.signer_sha256s) == 1
            and _digest(identity.signer_sha256s[0]))


def _unique_symbols(values):
    return (type(values) is tuple and all(type(v) is str and SYMBOL.fullmatch(v) for v in values)
            and len(set(values)) == len(values))


def admission_errors(review: ReleaseReview, observed: ApkFacts) -> list[str]:
    """Fail closed for wrong edition, ambiguous prior signer, or incomplete gates.

    Success is only agreement with independently supplied review records.
    No actual APK, key, build, user account, install or release is performed.
    """
    if type(review) is not ReleaseReview or type(observed) is not ApkFacts:
        return ["typed release review and observed APK evidence required"]
    errors = []
    def check(value, error):
        if not value:
            errors.append(error)
    ident = observed.identity
    if not _identity(ident):
        return ["commercial APK identity or signature record invalid"]
    check(type(review.source_commit) is str and COMMIT.fullmatch(review.source_commit) is not None
          and _digest(review.inventory_sha256)
          and observed.source_commit == review.source_commit
          and observed.inventory_sha256 == review.inventory_sha256, "source inventory mismatch")
    check(_version(review.version_code, review.version_name)
          and (ident.code, ident.name) == (review.version_code, review.version_name)
          and _digest(review.apk_sha256) and ident.sha256 == review.apk_sha256,
          "candidate version or exact byte digest mismatch")
    check(_digest(review.signer_sha256) and ident.signer_sha256s == (review.signer_sha256,)
          and review.signer_authorized_for_commercial is True
          and observed.signature_verified is True and observed.debug_cert is False,
          "authorized distribution certificate not verified")
    if review.first_commercial_release is True:
        check(review.previous_delivered is None, "first release contradicts prior delivery")
    elif review.first_commercial_release is False:
        prior = review.previous_delivered
        check(_identity(prior), "verified previously delivered commercial APK required")
        if _identity(prior):
            check(prior.signer_sha256s == ident.signer_sha256s,
                  "distribution signer continuity mismatch")
            check(ident.code > prior.code and ident.name != prior.name and ident.sha256 != prior.sha256,
                  "candidate must advance exact prior delivery")
    else:
        errors.append("first release or prior delivery status unresolved")
    check(observed.variant == "release" and observed.debuggable is False and observed.test_only is False,
          "debug, test or preview variant is not distributable")
    check(observed.backup_allowed is False and observed.cleartext_allowed is False,
          "backup or cleartext policy mismatch")
    check(type(observed.min_sdk) is int and observed.min_sdk == 26 and
          type(observed.target_sdk) is int and observed.target_sdk == 36,
          "SDK policy mismatch; revise independently for intended support")
    check(observed.launcher_activities == (LAUNCHER,), "wrong or multiple launchers")
    check(_unique_symbols(observed.permissions) and _unique_symbols(review.reviewed_permissions)
          and set(observed.permissions) == set(review.reviewed_permissions)
          and INTERNET in observed.permissions
          and not (set(observed.permissions) & FORBIDDEN), "unreviewed or excessive permission")
    check(_unique_symbols(observed.exported_components) and _unique_symbols(review.reviewed_exported_components)
          and set(observed.exported_components) == set(review.reviewed_exported_components)
          and set(observed.exported_components) == EXPECTED_EXPORTS,
          "exported component review mismatch")
    check(_reviewed_receiver(observed.exported_receivers)
          and _reviewed_receiver(review.reviewed_exported_receivers),
          "exported receiver protection or action review mismatch")
    check(observed.reader_enabled is True and observed.reader_origin == ORIGIN
          and review.production_reader_accepted is True,
          "commercial HTTPS reader disabled or not accepted")
    check(review.integrated_source_accepted is True and review.device_install_update_accepted is True
          and review.release_authorized is True,
          "source integration, actual device acceptance or release authorization missing")
    return errors
