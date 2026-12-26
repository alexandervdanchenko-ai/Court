"""Resolve only the existing versioned commercial launcher for config preview."""
import stat
from . import layout, product_scope

def installed_commercial_launcher():
    """No new trust decision: use the installed product's known launcher only."""
    try:
        if not product_scope.commercial() or not layout.versioned():
            return None
        root = layout.version_root()
        if root is None or not product_scope.is_own_root(root):
            return None
        path = layout.launcher_path()
        if path != root / layout.LAUNCHER_NAME or path.resolve(strict=True) != path.absolute():
            return None
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            return None
        return path
    except (OSError, ValueError, TypeError):
        return None
