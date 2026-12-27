"""Read-only, source-only commercial Android release metadata admission.

No signing, installation, network, SDK invocation or private key access. Reuse
the existing personal gate's public APK identity structure; commercial release
acceptance stays independently scoped. Callers must supply independently
verified facts, not self-asserted JSON as proof.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from verify_personal_update import Identity, DIGEST, MAX_VERSION_CODE

PACKAGE = "ru.danchenko.courtmonitor"
ORIGIN = "https://courtmonitor.ru"
LAUNCHER = PACKAGE + ".MainActivity"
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
          and LAUNCHER in observed.exported_components
          and PACKAGE + ".CommercialReaderActivity" not in observed.exported_components,
          "exported component review mismatch")
    check(observed.reader_enabled is True and observed.reader_origin == ORIGIN
          and review.production_reader_accepted is True,
          "commercial HTTPS reader disabled or not accepted")
    check(review.integrated_source_accepted is True and review.device_install_update_accepted is True
          and review.release_authorized is True,
          "source integration, actual device acceptance or release authorization missing")
    return errors
