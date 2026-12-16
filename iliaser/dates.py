"""Datumsangaben aus ILIAS lesen (deutsch, englisch, numerisch, relativ)."""
from __future__ import annotations

import re
from datetime import date, timedelta

MONTHS = {
    "jan": 1, "januar": 1, "january": 1, "feb": 2, "februar": 2, "february": 2,
    "mär": 3, "mar": 3, "märz": 3, "maerz": 3, "march": 3, "apr": 4, "april": 4,
    "mai": 5, "may": 5, "jun": 6, "juni": 6, "june": 6, "jul": 7, "juli": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "okt": 10, "oct": 10,
    "oktober": 10, "october": 10, "nov": 11, "november": 11, "dez": 12, "dec": 12,
    "dezember": 12, "december": 12,
}

_DATE_WORD = re.compile(r"(\d{1,2})\.?\s*([A-Za-zÄÖÜäöü]{3,10})\.?\s*(\d{4})")
_DATE_NUM = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")
_DATE_EN = re.compile(r"([A-Za-z]{3,10})\.?\s+(\d{1,2}),?\s+(\d{4})")
_DATE_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def parse_dates(text: str) -> list[date]:
    found: list[tuple[int, date]] = []
    for m in _DATE_WORD.finditer(text):
        mon = MONTHS.get(m.group(2).lower())
        if mon:
            found.append((m.start(), date(int(m.group(3)), mon, int(m.group(1)))))
    for m in _DATE_NUM.finditer(text):
        found.append((m.start(), date(int(m.group(3)), int(m.group(2)), int(m.group(1)))))
    for m in _DATE_EN.finditer(text):
        mon = MONTHS.get(m.group(1).lower())
        if mon:
            found.append((m.start(), date(int(m.group(3)), mon, int(m.group(2)))))
    for m in _DATE_ISO.finditer(text):
        found.append((m.start(), date(int(m.group(1)), int(m.group(2)), int(m.group(3)))))
    found.sort(key=lambda t: t[0])
    return [d for _, d in found]


_TIME = re.compile(r"(\d{1,2}):(\d{2})")
_RELATIVE = {"heute": 0, "today": 0, "gestern": -1, "yesterday": -1, "morgen": 1, "tomorrow": 1}


def normalize_datetime(text: str, today: date) -> str | None:
    """'7. Okt 2026, 09:40' -> '2026-10-07T09:40'; 'Heute, 09:40' -> heutiges Datum.

    Gibt None zurück, wenn der Text kein Datum ist.
    """
    t = text.strip()
    low = t.lower()
    d: date | None = None
    for word, delta in _RELATIVE.items():
        if low.startswith(word):
            d = today + timedelta(days=delta)
            break
    if d is None:
        try:
            dates = parse_dates(t)
        except ValueError:
            return None
        if len(dates) != 1:
            return None
        d = dates[0]
    tm = _TIME.search(t)
    return d.isoformat() + (f"T{int(tm.group(1)):02d}:{tm.group(2)}" if tm else "")
