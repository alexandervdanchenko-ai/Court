"""Offline payload estimates for the synthetic admin console. No I/O or actions."""
from dataclasses import dataclass

DAY = 86_400
MBIT = 1_000_000


@dataclass(frozen=True)
class Window:
    seconds: int
    required_bps_ceil: int
    remaining_bps_floor: int
    max_whole_downloads: int
    fits_average: bool


@dataclass(frozen=True)
class Estimate:
    package: str
    size_bytes: int
    users: int
    releases_per_month: int
    nominal_mbps: int
    reserve_pct: int
    budget_bps: int
    release_bytes: int
    monthly_bytes: int
    simultaneous_min_seconds_ceil: int
    day: Window
    week: Window
    source: str = "estimate"
    measured_bps: None = None


def _ceil(n, d):
    return (n + d - 1) // d


def estimate(*, package: str, size_bytes: int, users: int, releases_per_month: int,
             nominal_mbps: int = 100, reserve_pct: int = 30) -> Estimate:
    """One complete file per user per release. ZIP and EXE are alternatives.

    The reserve is a planning assumption, not bandwidth enforcement. Windows
    cover one release with ideal uniform delivery. No peaks, retries, overhead,
    overlapping releases or other traffic are inferred from the average.
    """
    if type(package) is not str or package not in ("ZIP", "EXE"):
        raise ValueError("package")
    for name, value, low, high in (
        ("size_bytes", size_bytes, 1, 2**31),
        ("users", users, 1, 1_000_000),
        ("releases_per_month", releases_per_month, 1, 4),
        ("nominal_mbps", nominal_mbps, 1, 100_000),
        ("reserve_pct", reserve_pct, 0, 99),
    ):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(name)

    budget = nominal_mbps * MBIT * (100 - reserve_pct) // 100
    volume = users * size_bytes
    bits = volume * 8

    def window(seconds):
        required = _ceil(bits, seconds)
        capacity = budget * seconds
        return Window(seconds, required, budget - required,
                      capacity // (8 * size_bytes), bits <= capacity)

    return Estimate(package, size_bytes, users, releases_per_month, nominal_mbps,
                    reserve_pct, budget, volume, volume * releases_per_month,
                    _ceil(bits, budget), window(DAY), window(7 * DAY))
