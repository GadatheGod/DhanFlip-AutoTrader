"""NSE trading holidays.

The executor idles on these dates (no scanning, no API spend). Only dates
verified against NSE's official calendar are included. Unknown dates are
ALWAYS treated as trading days — fail-safe, because a wrongly listed
holiday would miss real trades while a missing one only costs API calls.

When NSE publishes a new year's calendar, add the dates to
``config/holidays.txt`` (one YYYY-MM-DD per line, ``#`` comments allowed).
"""

from __future__ import annotations
from datetime import date
from pathlib import Path

# Official NSE equity/F&O trading holidays — verified 2026-12-09.
# 2027 official calendar not yet published by NSE; do not guess.
OFFICIAL = {
    "2026-12-25",  # Christmas (Friday)
}


def load_holidays(root=None) -> set:
    """Official dates plus any user-added ones from config/holidays.txt."""
    days = set(OFFICIAL)
    extra = (Path(root) if root else Path.cwd()) / "config" / "holidays.txt"
    if extra.exists():
        try:
            for line in extra.read_text(encoding="utf-8").splitlines():
                line = line.split("#")[0].strip()
                if line:
                    days.add(line)
        except OSError:
            pass
    return days


def is_holiday(day: date, root=None) -> bool:
    return day.isoformat() in load_holidays(root)
