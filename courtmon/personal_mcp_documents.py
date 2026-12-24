"""Personal MCP document extraction is limited to already-linked case folders.

This policy does not move/encrypt documents or change manually selected roots.
An automatically generated but unlinked folder is not an authorization grant.
"""
import os
import re
import stat
from pathlib import Path

_ALLOWED = {".pdf", ".docx", ".doc", ".txt", ".md", ".rtf", ".html", ".htm", ".csv",
            ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
_FORBIDDEN = {"cookies", "login data", "local state", "preferences", "web data", "credentials", "tokens",
              "token", "secrets", "secret", "passwords", "password", "config", "settings", ".git", ".ssh",
              ".gnupg", ".aws", ".azure", ".config", "browser", "user data", "profile", "profiles",
              "\u043f\u0430\u0440\u043e\u043b\u0438", "\u043f\u0430\u0440\u043e\u043b\u044c", "\u0441\u0435\u043a\u0440\u0435\u0442\u044b", "\u0441\u0435\u043a\u0440\u0435\u0442", "\u0442\u043e\u043a\u0435\u043d\u044b", "\u0442\u043e\u043a\u0435\u043d", "\u0432\u0435\u0431-\u043f\u0440\u043e\u0444\u0438\u043b\u044c", "\u0440\u0435\u0437\u0435\u0440\u0432\u043d\u044b\u0435 \u043a\u043e\u043f\u0438\u0438"}
_SENSITIVE_STEM = re.compile(r"(^|[\W_])(credentials?|passwords?|secrets?|tokens?|api[_-]?keys?|\u043f\u0430\u0440\u043e\u043b[\u044c\u0438]|\u0442\u043e\u043a\u0435\u043d[\u044b]?)([\W_]|$)", re.I)
_MAX_BYTES = 40 * 1024 * 1024
_DENIED = "\u041c\u043e\u0436\u043d\u043e \u0447\u0438\u0442\u0430\u0442\u044c \u0442\u043e\u043b\u044c\u043a\u043e \u0444\u0430\u0439\u043b\u044b \u0438\u0437 \u0441\u0443\u0449\u0435\u0441\u0442\u0432\u0443\u044e\u0449\u0438\u0445 \u043f\u0440\u0438\u0432\u044f\u0437\u0430\u043d\u043d\u044b\u0445 \u043f\u0430\u043f\u043e\u043a \u0434\u0435\u043b."


def _within(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _lexical(path):
    return Path(os.path.normcase(os.path.abspath(path)))


def _checked(path, directory=False):
    """Existing ordinary local path. Reject aliases/junctions and metadata errors."""
    try:
        path = Path(path)
        raw = str(path)
        if not path.is_absolute() or raw.startswith(("\\\\", "//")) or ".." in path.parts:
            return None
        if any(":" in part or "\0" in part for part in path.parts[1:]):
            return None
        resolved = Path(os.path.normcase(str(path.resolve(strict=True))))
        if _lexical(path) != resolved:
            return None
        # Examine all path components without following links; do not hydrate files.
        for item in (path, *path.parents):
            meta = item.lstat()
            if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 0x400:
                return None
        meta = path.lstat()
        if directory:
            if not stat.S_ISDIR(meta.st_mode):
                return None
        elif (not stat.S_ISREG(meta.st_mode) or meta.st_size > _MAX_BYTES or
              getattr(meta, "st_nlink", 1) > 1 or
              getattr(meta, "st_file_attributes", 0) & (0x1000 | 0x40000 | 0x400000)):
            return None
        return resolved
    except (OSError, ValueError, TypeError, RuntimeError):
        return None


def _protected(root):
    from . import paths
    home = _lexical(Path.home())
    app = _lexical(paths.app_dir())
    broad = [home, app, _lexical(paths.cases_root()), _lexical(paths.documents_dir())]
    broad += [home / n for n in ("Documents", "Desktop", "Downloads", "OneDrive")]
    for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        if os.environ.get(key):
            broad.append(_lexical(os.environ[key]))
    if root == Path(root.anchor) or any(_within(container, root) for container in broad):
        return True
    for key in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA", "LOCALAPPDATA"):
        if os.environ.get(key):
            protected = _lexical(os.environ[key])
            if _within(root, protected) or _within(protected, root):
                return True
    return any(part.casefold() in _FORBIDDEN for part in root.parts)


def require(db, value, case_id=None):
    """Require a currently linked root; optional case ID narrows a path-only call.

    Shared exact folders can cover multiple instances; a broad ancestor of another
    case link is not a grant. No generated folder is created by a read operation.
    """
    path = _checked(value)
    if (path is None or path.suffix.casefold() not in _ALLOWED or
            any(part.casefold() in _FORBIDDEN for part in path.parts) or
            path.stem.casefold() in _FORBIDDEN or _SENSITIVE_STEM.search(path.stem)):
        raise ValueError(_DENIED)
    roots = set()
    for case in db.cases():
        cid = case["id"]
        links = list(db.case_folder_paths(cid))
        # Legacy explicit case-folder field is also a user-linked root.
        if "folder" in case.keys() and case["folder"]:
            links.append(case["folder"])
        for link in links:
            root = _checked(link, directory=True) if link else None
            if root is not None and not _protected(root):
                roots.add((cid, root))
    for cid, root in roots:
        if case_id is not None and cid != case_id:
            continue
        if not _within(path, root):
            continue
        if any(other_cid != cid and other_root != root and _within(other_root, root)
               for other_cid, other_root in roots):
            continue
        return Path(value)  # preserve original spelling for the OCR index
    raise ValueError(_DENIED)
