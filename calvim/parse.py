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


MAX_REMINDER = dt.timedelta(days=7)
_UNITS = {"d": 1440, "day": 1440, "days": 1440, "h": 60, "hr": 60, "hrs": 60, "hour": 60, "hours": 60,
          "m": 1, "min": 1, "mins": 1, "minute": 1, "minutes": 1, "": 1}


def parse_duration(text: str) -> dt.timedelta:
    """How long before: 10, 10m, 2h, 1h30m, 1h 30, 1.5h, 90 min, 1d. A bare number is minutes."""
    s = text.strip().lower().replace(",", " ")
    if not s:
        raise ValueError("a reminder time is needed, like 10m or 2h")
    parts = re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]*)", s)
    if not parts or re.sub(r"[\d.\sa-z]", "", s) or "".join(n + u for n, u in parts) != s.replace(" ", ""):
        raise ValueError(f"can't read reminder {text.strip()!r}: try 10m or 2h")
    minutes = 0.0
    for number, unit in parts:
        if unit not in _UNITS:
            raise ValueError(f"can't read reminder {text.strip()!r}: try 10m or 2h")
        minutes += float(number) * _UNITS[unit]
    result = dt.timedelta(minutes=round(minutes))
    if result > MAX_REMINDER:
        raise ValueError("reminders can be up to 7 days before")
    return result


def format_duration(value: dt.timedelta) -> str:
    """10m, 2h, 1h30m, 1d: the form's own shorthand."""
    minutes = int(value.total_seconds() // 60)
    if minutes == 0:
        return "0m"
    out = ""
    for size, unit in ((1440, "d"), (60, "h"), (1, "m")):
        if minutes >= size:
            out += f"{minutes // size}{unit}"
            minutes %= size
    return out


def describe_duration(value: dt.timedelta) -> str:
    """'2 hours', '1 hour 30 minutes', '10 minutes', for notifications."""
    minutes = max(0, round(value.total_seconds() / 60))
    words = []
    for size, unit in ((1440, "day"), (60, "hour"), (1, "minute")):
        if minutes >= size:
            n, minutes = divmod(minutes, size)
            words.append(f"{n} {unit}{'s' if n != 1 else ''}")
    return " ".join(words) or "0 minutes"
