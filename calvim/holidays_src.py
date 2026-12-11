"""Public and school holidays, worked out offline from the `holidays` library.

The region comes from the system time zone (Australia/Sydney -> AU-NSW), so no
location lookup leaves the machine. It can be set in config.toml or with
``:holidays AU-VIC`` / ``:holidays off``.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from .store import LOCAL_TZ, CalendarInfo, Occurrence

try:
    import holidays as _lib
except ImportError:  # calvim still runs without it, just without holidays
    _lib = None

PUBLIC_ID = "holidays"
SCHOOL_ID = "school-holidays"
IDS = (PUBLIC_ID, SCHOOL_ID)

# Australian states can be told apart by time zone; elsewhere the country is used.
AU_STATES = {
    "Sydney": "NSW", "Canberra": "ACT", "ACT": "ACT", "NSW": "NSW", "Lord_Howe": "NSW",
    "Broken_Hill": "NSW Western", "Yancowinna": "NSW Western", "Melbourne": "VIC", "Victoria": "VIC",
    "Brisbane": "QLD", "Lindeman": "QLD", "Queensland": "QLD", "Adelaide": "SA", "South": "SA",
    "Darwin": "NT", "North": "NT", "Perth": "WA", "West": "WA", "Eucla": "WA",
    "Hobart": "TAS", "Tasmania": "TAS", "Currie": "TAS",
}


def available() -> bool:
    return _lib is not None


def zone_name() -> str:
    return getattr(LOCAL_TZ, "key", "") or ""


def detect_region() -> str | None:
    """A region like 'AU-NSW' or 'DE' from the time zone, or None if unknown."""
    zone = zone_name()
    country = None
    try:
        for line in Path("/usr/share/zoneinfo/zone.tab").read_text().splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and not line.startswith("#") and parts[2] == zone:
                country = parts[0]
                break
    except OSError:
        pass
    if country is None and zone.startswith("Australia/"):
        country = "AU"  # old link names like Australia/ACT aren't in zone.tab
    if country is None:
        return None
    if country == "AU":
        state = AU_STATES.get(zone.split("/")[-1])
        if state:
            return f"AU-{state}"
    return country


def split_region(region: str) -> tuple[str, str | None]:
    country, _, subdiv = region.partition("-")
    return country.upper(), (subdiv or None)


def check_region(region: str) -> str | None:
    """None when the region is usable, else why not."""
    if _lib is None:
        return "the holidays library isn't installed"
    country, subdiv = split_region(region)
    supported = _lib.list_supported_countries()
    if country not in supported:
        return f"no holiday data for country {country}"
    if subdiv and subdiv not in supported[country]:
        names = ", ".join(s for s in supported[country] if s.isupper() or len(s) <= 4) or "none"
        return f"{country} has no region {subdiv} (try: {names})"
    return None


class Holidays:
    def __init__(self, region: str | None, school: bool = True) -> None:
        self.region = region if region and check_region(region) is None else None
        self.school = school
        self._cache: dict[tuple[int, int], list[Occurrence]] = {}
        self.has_school = False
        if self.region:
            country, _ = split_region(self.region)
            cls = _lib.country_holidays(country).__class__
            self.categories = set(getattr(cls, "supported_categories", ("public",)))
            self.has_school = "school" in self.categories

    @property
    def enabled(self) -> bool:
        return self.region is not None

    def calendars(self) -> list[CalendarInfo]:
        if not self.enabled:
            return []
        out = [CalendarInfo(PUBLIC_ID, Path(), "Public holidays")]
        if self.school and self.has_school:
            out.append(CalendarInfo(SCHOOL_ID, Path(), "School holidays"))
        return out

    def _table(self, years: range, categories: tuple[str, ...]):
        country, subdiv = split_region(self.region)
        wanted = tuple(c for c in categories if c in self.categories)
        if not wanted:
            return {}
        return _lib.country_holidays(country, subdiv=subdiv, years=years, categories=wanted)

    def _build(self, first_year: int, last_year: int) -> list[Occurrence]:
        years = range(first_year, last_year + 1)
        out: list[Occurrence] = []
        for day, names in sorted(self._table(years, ("public", "bank")).items()):
            for name in dict.fromkeys(n.strip() for n in names.split(";")):
                out.append(self._occ(PUBLIC_ID, name, day, day + dt.timedelta(days=1)))
        if self.school and self.has_school:
            # The library lists school holidays day by day; show each break as one span.
            days: dict[str, list[dt.date]] = {}
            for day, names in self._table(years, ("school",)).items():
                for name in names.split(";"):
                    days.setdefault(name.replace("(observed)", "").strip(), []).append(day)
            for name, dates in days.items():
                dates = sorted(set(dates))
                start = prev = dates[0]
                for day in dates[1:] + [None]:
                    if day is None or day - prev > dt.timedelta(days=1):
                        out.append(self._occ(SCHOOL_ID, name, start, prev + dt.timedelta(days=1)))
                        start = day
                    prev = day or prev
        return out

    @staticmethod
    def _occ(calendar: str, name: str, start: dt.date, end: dt.date) -> Occurrence:
        return Occurrence(uid=f"{calendar}:{start.isoformat()}:{name}", calendar=calendar, path=Path(),
                          title=name, start=start, end=end, all_day=True)

    def occurrences(self, first: dt.date, last: dt.date) -> list[Occurrence]:
        if not self.enabled:
            return []
        # A year either side, so breaks that cross New Year come out whole.
        key = (first.year - 1, last.year + 1)
        if key not in self._cache:
            self._cache = {key: self._build(*key)}
        return [o for o in self._cache[key] if o.start <= last and o.end > first]  # type: ignore[operator]
