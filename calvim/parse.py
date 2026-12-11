"""Forgiving date and time input for the event form."""

from __future__ import annotations

import datetime as dt
import re

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
FULL_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
               "september", "october", "november", "december"]
SEP = r"[\s/.,\-]*"        # any mix of spaces and separators, or none: 15feb25 works
ORD = r"(?:st|nd|rd|th)?"   # 15th, 1st


def month_number(word: str) -> int | None:
    """jan, Jan., january, sept -> 1..12; a prefix of at least 3 letters."""
    word = word.lower().rstrip(".")
    if word == "sept":
        return 9
    for i, full in enumerate(FULL_MONTHS):
        if len(word) >= 3 and full.startswith(word):
            return i + 1
    return None


def full_year(text: str | None, default: int, today: dt.date) -> int:
    if not text:
        return default
    year = int(text)
    if year < 100:  # 25 -> 2025, 99 -> 1999: the century that's nearer
        year += 2000
        if year > today.year + 50:
            year -= 100
    return year


def make_date(text: str, year: int, month: int, day: int) -> dt.date:
    try:
        return dt.date(year, month, day)
    except ValueError:
        raise ValueError(f"no such date {text.strip()!r}") from None


def parse_date(text: str, today: dt.date | None = None) -> dt.date:
    """Dates as people type them. ``today`` is the reference: dates with no
    year take its year, and weekdays and +N count from it.

    today, tomorrow, yesterday, +3, -2w, fri (the next one), 2026-12-24,
    24/12, 24/12/26, 24-12-2026, 24.12, 15 feb, 15feb25, 15th February 2025,
    feb 15, Feb 15 2025, feb (the 1st), feb 2027.
    """
    today = today or dt.date.today()
    s = " ".join(text.strip().lower().split())
    if not s or s in ("today", "tod"):
        return today
    if s in ("tomorrow", "tom", "tmr"):
        return today + dt.timedelta(days=1)
    if s in ("yesterday",):
        return today - dt.timedelta(days=1)
    m = re.fullmatch(r"([+-])\s*(\d+)\s*([dw]?)", s)
    if m:
        n = int(m.group(2)) * (7 if m.group(3) == "w" else 1)
        return today + dt.timedelta(days=n if m.group(1) == "+" else -n)
    for i, name in enumerate(WEEKDAYS):
        if s.startswith(name):
            ahead = (i - today.weekday()) % 7 or 7
            return today + dt.timedelta(days=ahead)
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return make_date(text, int(m.group(1)), int(m.group(2)), int(m.group(3)))
    # 15 feb, 15feb25, 15th of february 2025
    m = re.fullmatch(rf"(\d{{1,2}}){ORD}{SEP}(?:of\s*)?([a-z]+)\.?(?:{SEP}(\d{{4}}|\d{{2}}))?", s)
    if m and month_number(m.group(2)):
        year = full_year(m.group(3), today.year, today)
        return make_date(text, year, month_number(m.group(2)), int(m.group(1)))
    # feb 15, feb 15 2025, feb 15, 25
    m = re.fullmatch(rf"([a-z]+)\.?{SEP}(\d{{1,2}}){ORD}(?:[\s/.,\-]+(\d{{4}}|\d{{2}}))?", s)
    if m and month_number(m.group(1)):
        year = full_year(m.group(3), today.year, today)
        return make_date(text, year, month_number(m.group(1)), int(m.group(2)))
    # feb, feb 2027: the 1st of that month
    m = re.fullmatch(rf"([a-z]+)\.?(?:{SEP}(\d{{4}}))?", s)
    if m and month_number(m.group(1)):
        return make_date(text, full_year(m.group(2), today.year, today), month_number(m.group(1)), 1)
    # 15/2, 15/2/25, 15-2-2025, 15.2.25: day/month, as written in Australia
    m = re.fullmatch(r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})(?:\s*[/.\-]\s*(\d{4}|\d{2}))?", s)
    if m:
        year = full_year(m.group(3), today.year, today)
        return make_date(text, year, int(m.group(2)), int(m.group(1)))
    raise ValueError(f"can't read date {text!r}")


def parse_time(text: str) -> dt.time:
    """9, 9:30, 0930, 930, 9am, 2:15pm, 14:00, noon, midnight."""
    s = text.strip().lower().replace(" ", "").replace(".", ":")
    if s == "noon":
        return dt.time(12, 0)
    if s == "midnight":
        return dt.time(0, 0)
    m = re.fullmatch(r"(\d{1,2})(?::?(\d{2}))?(am|pm|a|p)?", s)
    if not m:
        raise ValueError(f"can't read time {text!r}")
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    suffix = m.group(3)
    if suffix:
        if not 1 <= hour <= 12:
            raise ValueError(f"can't read time {text!r}")
        hour = hour % 12 + (12 if suffix.startswith("p") else 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"can't read time {text!r}")
    return dt.time(hour, minute)


def format_time(value: dt.datetime | dt.time) -> str:
    return value.strftime("%H:%M")
