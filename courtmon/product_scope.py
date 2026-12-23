"""Names for separate personal and commercial installations; no environment edition switch."""
import os
from pathlib import Path


def commercial():
    from .build_config import COMMERCIAL_BUILD
    return COMMERCIAL_BUILD


def display_name():
    """Visible Windows/app name; technical product scope is independent."""
    return "CourtMonitor — коммерческая версия" if commercial() else "Мониторинг судебных дел"


def product_name():
    return "CourtMonitor-commercial" if commercial() else "CourtMonitor"


def local_root():
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / product_name()


def home_env():
    return "COURTMON_COMMERCIAL_HOME" if commercial() else "COURTMON_HOME"


def index_env(suffix):
    return ("COURTMON_COMMERCIAL_INDEX_" if commercial() else "COURTMON_INDEX_") + suffix


def documents_folder():
    return "Мониторинг дел (CourtMonitor Commercial)" if commercial() else "Мониторинг дел"


def run_value():
    return "CourtMonitorCommercial" if commercial() else "CourtMonitor"


def app_user_model_id():
    return "Danchenko.CourtMonitor.Commercial" if commercial() else "Danchenko.CourtMonitor"


def mcp_names():
    keys = ("court-monitor", "consultant", "consultant-flash")
    return tuple(k + "-commercial" for k in keys) if commercial() else keys


def is_own_root(root):
    try:
        # Distinct fixed root; resolve also catches a junction/symlink into personal.
        supplied = Path(root)
        expected = local_root()
        return (os.path.normcase(os.path.abspath(supplied)) == os.path.normcase(os.path.abspath(expected))
                and os.path.normcase(str(supplied.resolve())) == os.path.normcase(str(expected.absolute())))
    except (OSError, ValueError, TypeError):
        return False
