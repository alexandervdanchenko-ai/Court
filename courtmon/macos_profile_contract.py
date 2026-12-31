"""Dormant lexical macOS profile proposal; NOT an installed-bundle admission layer.

No filesystem, OS detection, Keychain, network or startup integration. These
provisional strings are only for isolated contract tests. Real macOS bundle,
APFS aliases/symlinks, UID/ACL, Keychain and update acceptance are unproven.
"""
from dataclasses import dataclass
from pathlib import PurePosixPath
import unicodedata


class ProfileContractError(ValueError):
    pass


# Deliberately separate editions. Diagnostic never has a release channel.
_NAMES = {
    "personal": ("CourtMonitor-personal", "CourtMonitor Personal.app", "personal-macos-arm64"),
    "commercial": ("CourtMonitor-commercial", "CourtMonitor Commercial.app", "commercial-macos-arm64"),
    "diagnostic": ("CourtMonitor-diagnostic", "CourtMonitor Diagnostic.app", None),
}


@dataclass(frozen=True)
class MacProfileContract:
    edition: str
    architecture: str
    bundle: PurePosixPath
    application_support: PurePosixPath
    cache: PurePosixPath
    logs: PurePosixPath
    update_staging: PurePosixPath
    update_channel: str | None
    documents: PurePosixPath | None


def _absolute(raw: str) -> PurePosixPath:
    # Validate raw components before PurePosixPath can silently normalize them.
    if type(raw) is not str or not raw.startswith("/") or raw == "/":
        raise ProfileContractError("canonical absolute path required")
    if any(ord(c) < 32 or ord(c) == 127 for c in raw) or "\\" in raw:
        raise ProfileContractError("invalid path character")
    components = raw[1:].split("/")
    if any(part in ("", ".", "..") for part in components):
        raise ProfileContractError("ambiguous path")
    return PurePosixPath(raw)


def _comparison_parts(path: PurePosixPath) -> tuple[str, ...]:
    # Conservative lexical refusal for case/Unicode aliases, not APFS identity.
    return tuple(unicodedata.normalize("NFC", part).casefold() for part in path.parts)


def _overlaps(a: PurePosixPath, b: PurePosixPath) -> bool:
    aa, bb = _comparison_parts(a), _comparison_parts(b)
    length = min(len(aa), len(bb))
    return aa[:length] == bb[:length]


def plan_profile(*, platform: str, architecture: str, edition: str,
                 home: str, documents: str | None = None) -> MacProfileContract:
    """Calculate proposed isolated paths; never touch or resolve any real path.

    A constrained standard /Users/<name> lexical model is intentional.
    Nonstandard homes, Intel and other platforms need separate native acceptance.
    No documents destination is selected unless explicitly supplied.
    """
    if type(platform) is not str or platform != "darwin":
        raise ProfileContractError("unsupported platform")
    if type(architecture) is not str or architecture != "arm64":
        raise ProfileContractError("unsupported architecture")
    if type(edition) is not str or edition not in _NAMES:
        raise ProfileContractError("unknown edition")
    home_path = _absolute(home)
    if len(home_path.parts) != 3 or home_path.parts[:2] != ("/", "Users"):
        raise ProfileContractError("standard /Users/<name> home required")
    if home_path.name.casefold() == "shared":
        raise ProfileContractError("shared home not eligible")
    library = home_path / "Library"
    profile_name, bundle_name, update_channel = _NAMES[edition]
    application_support = library / "Application Support" / profile_name
    cache = library / "Caches" / profile_name
    logs = library / "Logs" / profile_name
    bundle = PurePosixPath("/Applications") / bundle_name
    doc_path = None if documents is None else _absolute(documents)
    if doc_path is not None:
        in_home = doc_path.parts[:len(home_path.parts)] == home_path.parts and doc_path != home_path
        in_volume_folder = doc_path.parts[:2] == ("/", "Volumes") and len(doc_path.parts) >= 4
        if not (in_home or in_volume_folder):
            raise ProfileContractError("documents must be inside selected home or volume folder")
        # A copied .app can also be under the home directory or on a volume.
        # Check below the selected home or mount point, excluding its own name.
        parent_depth = len(home_path.parts) if in_home else len(PurePosixPath("/Volumes").parts) + 1
        if any(part.casefold().endswith(".app") for part in doc_path.parts[parent_depth:]):
            raise ProfileContractError("documents inside application bundle")
        # Keep document material separate from all managed profile and app
        # locations, including their ancestors. Do not select or create them.
        for other_name, other_bundle, _ in _NAMES.values():
            roots = (library / "Application Support" / other_name,
                     library / "Caches" / other_name,
                     library / "Logs" / other_name,
                     PurePosixPath("/Applications") / other_bundle)
            if any(_overlaps(doc_path, root) for root in roots):
                raise ProfileContractError("documents overlap managed locations")
        # No document material in the entire system Applications or user's
        # Library tree. Actual local-vs-network and permissions require native
        # validation even for an otherwise valid lexical plan.
        if _overlaps(doc_path, PurePosixPath("/Applications")) or _overlaps(doc_path, library):
            raise ProfileContractError("documents overlap reserved locations")
    return MacProfileContract(edition, architecture, bundle, application_support,
                              cache, logs, application_support / "Updates",
                              update_channel, doc_path)
