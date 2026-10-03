"""Data model: disk status, severity and display formatting (pure functions)."""

import enum
from dataclasses import dataclass, field

from .strings import T

LABEL_FORMATS = ("free", "free_percent", "free_and_percent", "used_percent")
UNITS = ("si", "iec")
UNAVAILABLE_LABEL = "--"

_SI_UNITS = ("B", "kB", "MB", "GB", "TB", "PB", "EB")
_IEC_UNITS = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB")
_TERA_INDEX = 4


class Severity(enum.IntEnum):
    OK = 0
    WARNING = 1
    CRITICAL = 2


@dataclass
class DiskStatus:
    """Result of measuring one monitored mount point."""

    mount: str
    available: bool = False
    free_bytes: int = 0
    used_bytes: int = 0
    total_bytes: int = 0
    device: str = ""
    fstype: str = ""
    model: str = ""
    is_ssd: bool | None = None
    disks: list = field(default_factory=list)

    @property
    def used_fraction(self):
        """Used ratio computed like `df` Use% (reserved blocks excluded)."""
        denom = self.free_bytes + self.used_bytes
        return self.used_bytes / denom if denom > 0 else 0.0

    @property
    def free_percent(self):
        return 100.0 * (1.0 - self.used_fraction)

    @property
    def used_percent_int(self):
        return int(round(self.used_fraction * 100))

    @property
    def free_percent_int(self):
        return 100 - self.used_percent_int

    def to_dict(self):
        return {
            "mount": self.mount,
            "available": self.available,
            "free_bytes": self.free_bytes,
            "used_bytes": self.used_bytes,
            "total_bytes": self.total_bytes,
            "used_fraction": round(self.used_fraction, 6),
            "device": self.device,
            "fstype": self.fstype,
            "model": self.model,
            "is_ssd": self.is_ssd,
            "disks": list(self.disks),
        }


def format_bytes(n, units="si"):
    """Format a byte count following the display rules of the design (6.1).

    < 10 -> one decimal, >= 10 -> integer, TB and above -> two decimals.
    A value that would round to 1000 or more is promoted to the next unit.
    """
    base = 1000 if units == "si" else 1024
    names = _SI_UNITS if units == "si" else _IEC_UNITS
    n = max(0, int(n))
    if n < base:
        return f"{n} B"
    idx = 0
    value = float(n)
    while value >= base and idx < len(names) - 1:
        value /= base
        idx += 1
    while True:
        text = _format_value(value, idx)
        if float(text) >= 1000 and idx < len(names) - 1:
            value /= base
            idx += 1
            continue
        return f"{text} {names[idx]}"


def _format_value(value, idx):
    if idx >= _TERA_INDEX:
        return f"{value:.2f}"
    if round(value, 1) < 10:
        return f"{value:.1f}"
    return f"{value:.0f}"


def format_label(status, label_format="free", units="si"):
    """Text shown next to the top-bar icon."""
    if status is None or not status.available:
        return UNAVAILABLE_LABEL
    free = format_bytes(status.free_bytes, units)
    if label_format == "free_percent":
        return f"{status.free_percent_int}%"
    if label_format == "free_and_percent":
        return f"{free} ({status.free_percent_int}%)"
    if label_format == "used_percent":
        return T("used_suffix", pct=status.used_percent_int)
    return free


def menu_line(status, units="si"):
    if not status.available:
        return T("menu_unavailable", mount=status.mount)
    return T("menu_info", mount=status.mount,
             free=format_bytes(status.free_bytes, units),
             total=format_bytes(status.total_bytes, units),
             pct=status.free_percent_int)


def tooltip_line(status, units="si"):
    if not status.available:
        return T("tooltip_unavailable", mount=status.mount)
    return T("tooltip_line", mount=status.mount,
             free=format_bytes(status.free_bytes, units),
             total=format_bytes(status.total_bytes, units))


def evaluate_severity(free_percent, previous, warn, crit, hysteresis=1.0):
    """Severity for a free-space percentage, with hysteresis on recovery.

    Leaving a level requires the free percentage to reach threshold + hysteresis;
    entering a worse level happens as soon as it drops below the threshold.
    """
    crit_line = crit + hysteresis if previous >= Severity.CRITICAL else crit
    warn_line = warn + hysteresis if previous >= Severity.WARNING else warn
    if free_percent < crit_line:
        return Severity.CRITICAL
    if free_percent < warn_line:
        return Severity.WARNING
    return Severity.OK


class SeverityTracker:
    """Per-mount severity with hysteresis, reporting notification events.

    update() returns a list of (event, mount, severity) where event is
    "notify" when a mount gets worse and "withdraw" when it improves or
    disappears. A mount that stays at the same level produces nothing, so a
    notification is shown once per drop below a threshold.
    """

    def __init__(self):
        self.levels = {}

    def reset(self):
        """Forget history (e.g. after thresholds change) without losing mounts."""
        self.levels = {mount: Severity.OK for mount in self.levels}

    def update(self, statuses, warn, crit):
        events = []
        mounts = {s.mount for s in statuses}
        for mount in [m for m in self.levels if m not in mounts]:
            del self.levels[mount]
            events.append(("withdraw", mount, Severity.OK))
        for status in statuses:
            if not status.available:
                continue
            previous = self.levels.get(status.mount, Severity.OK)
            current = evaluate_severity(status.free_percent, previous, warn, crit)
            self.levels[status.mount] = current
            if current > previous:
                events.append(("notify", status.mount, current))
            elif current < previous:
                events.append(("withdraw", status.mount, current))
        return events

    def worst(self, statuses):
        return max((self.levels.get(s.mount, Severity.OK) for s in statuses if s.available),
                   default=Severity.OK)
