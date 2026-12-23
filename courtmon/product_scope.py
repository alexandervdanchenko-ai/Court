"""Names for separate personal and commercial installations; no environment edition switch."""
import os
from pathlib import Path


def commercial():
    from .build_config import COMMERCIAL_BUILD
    return COMMERCIAL_BUILD


def local_pilot():
    from .build_config import LOCAL_PILOT_BUILD
    return LOCAL_PILOT_BUILD


def display_name():
    """Visible Windows/app name; technical product scope is independent."""
    if local_pilot():
        return "CourtMonitor — локальный тест"
    return "CourtMonitor — коммерческая версия" if commercial() else "Мониторинг судебных дел"


def product_name():
    if local_pilot():
        return "CourtMonitor-local-pilot"
    return "CourtMonitor-commercial" if commercial() else "CourtMonitor"


def local_root():
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / product_name()


def home_env():
    if local_pilot():
        return "COURTMON_LOCAL_PILOT_HOME"
    return "COURTMON_COMMERCIAL_HOME" if commercial() else "COURTMON_HOME"


def index_env(suffix):
    if local_pilot():
        return "COURTMON_LOCAL_PILOT_INDEX_" + suffix
    return ("COURTMON_COMMERCIAL_INDEX_" if commercial() else "COURTMON_INDEX_") + suffix


def documents_folder():
    if local_pilot():
        return "Мониторинг дел (CourtMonitor Local Pilot)"
    return "Мониторинг дел (CourtMonitor Commercial)" if commercial() else "Мониторинг дел"


def run_value():
    if local_pilot():
        return "CourtMonitorLocalPilot"
    return "CourtMonitorCommercial" if commercial() else "CourtMonitor"


def app_user_model_id():
    if local_pilot():
        return "Danchenko.CourtMonitor.LocalPilot"
    return "Danchenko.CourtMonitor.Commercial" if commercial() else "Danchenko.CourtMonitor"


def mcp_names():
    keys = ("court-monitor", "consultant", "consultant-flash")
    if local_pilot():
        return tuple(k + "-local-pilot" for k in keys)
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
