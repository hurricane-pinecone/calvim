"""Event storage: a vdir of iCalendar files.

Each calendar is a directory under ``calendars/`` holding one ``.ics`` file per
event (a "vdir", the layout khal and vdirsyncer use). A directory may hold
``displayname`` and ``color`` files naming and colouring the calendar.
"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr
from icalendar import Alarm as IAlarm
from icalendar import Calendar as ICalendar
from icalendar import Event as IEvent

DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "calvim"
CALENDARS_DIR = DATA_DIR / "calendars"
LOCAL_CALENDAR = "personal"
MAX_OCCURRENCES = 2000

# Repeat choices offered when adding or editing, as RRULE parts.
REPEATS = {
    "none": ("Doesn't repeat", None),
    "daily": ("Every day", {"FREQ": "DAILY"}),
    "weekdays": ("Every weekday (Mon–Fri)", {"FREQ": "WEEKLY", "BYDAY": ["MO", "TU", "WE", "TH", "FR"]}),
    "weekly": ("Every week", {"FREQ": "WEEKLY"}),
    "fortnightly": ("Every 2 weeks", {"FREQ": "WEEKLY", "INTERVAL": 2}),
    "monthly": ("Every month", {"FREQ": "MONTHLY"}),
    "yearly": ("Every year", {"FREQ": "YEARLY"}),
}
KEEP = object()  # "leave the reminder as it is" when updating
NO_REMINDER_FLAG = "X-CALVIM-NO-REMINDER"  # one occurrence with its series' reminder turned off
CUSTOM_REPEAT = "custom"  # a rule calvim didn't write (e.g. from Google): kept as it is


def local_zone() -> dt.tzinfo:
    """The system time zone, as an IANA zone when /etc/localtime names one."""
    target = os.path.realpath("/etc/localtime")
    if "zoneinfo/" in target:
        try:
            return ZoneInfo(target.split("zoneinfo/", 1)[1])
        except Exception:
            pass
    return dt.datetime.now().astimezone().tzinfo


LOCAL_TZ = local_zone()


@dataclass
class CalendarInfo:
    id: str
    path: Path
    name: str
    color: str | None = None
    remote: bool = False


@dataclass
class Occurrence:
    """One showing of an event on the calendar (a recurring event has many)."""

    uid: str
    calendar: str
    path: Path
    title: str
    start: dt.datetime | dt.date
    end: dt.datetime | dt.date
    all_day: bool
    location: str = ""
    notes: str = ""
    recurring: bool = False
    recurrence_id: dt.datetime | dt.date | None = None
    reminders: tuple[dt.timedelta, ...] = ()  # how long before the start, soonest first

    @property
    def reminder(self) -> dt.timedelta | None:
        return self.reminders[0] if self.reminders else None

    def start_dt(self) -> dt.datetime:
        return as_local_datetime(self.start)

    def end_dt(self) -> dt.datetime:
        return as_local_datetime(self.end)

    def covers(self, day: dt.date) -> bool:
        """Whether the occurrence shows on this day."""
        if self.all_day:
            return self.start <= day < self.end  # type: ignore[operator]
        start, end = self.start_dt(), self.end_dt()
        day_start = dt.datetime.combine(day, dt.time(), LOCAL_TZ)
        day_end = day_start + dt.timedelta(days=1)
        if end <= start:
            return day_start <= start < day_end
        return start < day_end and end > day_start


def as_local_datetime(value: dt.datetime | dt.date) -> dt.datetime:
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=LOCAL_TZ)
        return value.astimezone(LOCAL_TZ)
    return dt.datetime.combine(value, dt.time(), LOCAL_TZ)


def _text(component, key: str) -> str:
    value = component.get(key)
    return str(value) if value is not None else ""


def _dt_value(component, key: str):
    prop = component.get(key)
    return prop.dt if prop is not None else None


def _normalize(value):
    """Floating times are local; aware times stay in their own zone."""
    if isinstance(value, dt.datetime) and value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_TZ)
    return value


def _key(value) -> str:
    """A comparable key for RECURRENCE-ID and EXDATE matching."""
    if isinstance(value, dt.datetime):
        return value.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    return value.strftime("%Y%m%d")


@dataclass
class _Series:
    uid: str
    calendar: str
    path: Path
    master: IEvent | None = None
    overrides: list[IEvent] = field(default_factory=list)


class Store:
    def __init__(self, root: Path = CALENDARS_DIR):
        self.root = root
        self._cache: dict[Path, tuple[float, list[IEvent]]] = {}
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / LOCAL_CALENDAR).mkdir(exist_ok=True)
        name_file = self.root / LOCAL_CALENDAR / "displayname"
        if not name_file.exists():
            name_file.write_text("Personal")

    # ------------------------------------------------------------ calendars
    def calendars(self) -> list[CalendarInfo]:
        out = []
        for path in sorted(p for p in self.root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            name_file, color_file = path / "displayname", path / "color"
            name = name_file.read_text().strip() if name_file.exists() else path.name
            color = color_file.read_text().strip() if color_file.exists() else None
            if color and not (color.startswith("#") and len(color) in (7, 9)):
                color = None
            out.append(CalendarInfo(path.name, path, name or path.name, color[:7] if color else None,
                                    remote=path.name != LOCAL_CALENDAR))
        # Remote calendars first: that's where new events are most useful.
        out.sort(key=lambda c: (not c.remote, c.name.lower()))
        return out

    # ------------------------------------------------------------- reading
    def _events_in(self, path: Path) -> list[IEvent]:
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            return []
        cached = self._cache.get(path)
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            cal = ICalendar.from_ical(path.read_bytes())
            events = [c for c in cal.walk("VEVENT")]
        except Exception:
            events = []
        self._cache[path] = (mtime, events)
        return events

    def _series(self) -> list[_Series]:
        series: dict[tuple[str, str], _Series] = {}
        for cal in self.calendars():
            for path in cal.path.glob("*.ics"):
                for event in self._events_in(path):
                    uid = _text(event, "UID") or path.stem
                    entry = series.setdefault((cal.id, uid), _Series(uid, cal.id, path))
                    if event.get("RECURRENCE-ID") is not None:
                        entry.overrides.append(event)
                    else:
                        entry.master = event
                        entry.path = path
        return list(series.values())

    @staticmethod
    def _alarms(event: IEvent) -> list[dt.timedelta]:
        """Reminders set relative to the start: TRIGGER:-PT10M is 10 minutes before."""
        out = []
        for alarm in event.subcomponents:
            if alarm.name != "VALARM":
                continue
            trigger = alarm.get("TRIGGER")
            value = getattr(trigger, "dt", None)
            if not isinstance(value, dt.timedelta):
                continue  # absolute times are rare; skipped
            if str(trigger.params.get("RELATED", "START")).upper() != "START":
                continue
            if value <= dt.timedelta(0):
                out.append(-value)
        return sorted(set(out))

    def _reminders(self, series: _Series, event: IEvent) -> tuple[dt.timedelta, ...]:
        own = self._alarms(event)
        if own or event is series.master or event.get(NO_REMINDER_FLAG) is not None or series.master is None:
            return tuple(own)
        return tuple(self._alarms(series.master))  # a moved occurrence keeps its series' reminder

    @staticmethod
    def _set_reminder(event: IEvent, reminder: dt.timedelta | None, title: str) -> None:
        event.subcomponents = [c for c in event.subcomponents if c.name != "VALARM"]
        if NO_REMINDER_FLAG in event:
            del event[NO_REMINDER_FLAG]
        if reminder is None:
            if event.get("RECURRENCE-ID") is not None:
                event.add(NO_REMINDER_FLAG, "TRUE")
            return
        alarm = IAlarm()
        alarm.add("ACTION", "DISPLAY")
        alarm.add("DESCRIPTION", title or "Reminder")
        alarm.add("TRIGGER", -reminder)
        event.add_component(alarm)

    def _occurrence(self, series: _Series, event: IEvent, start, end, recurring: bool, rid=None) -> Occurrence:
        all_day = not isinstance(start, dt.datetime)
        return Occurrence(
            uid=series.uid, calendar=series.calendar, path=series.path,
            title=_text(event, "SUMMARY") or "(no title)",
            start=start if all_day else start.astimezone(LOCAL_TZ),
            end=end if all_day else end.astimezone(LOCAL_TZ),
            all_day=all_day, location=_text(event, "LOCATION"),
            notes=_text(event, "DESCRIPTION"), recurring=recurring, recurrence_id=rid,
            reminders=() if all_day else self._reminders(series, event),
        )

    @staticmethod
    def _bounds(event: IEvent):
        start = _normalize(_dt_value(event, "DTSTART"))
        if start is None:
            return None, None
        end = _normalize(_dt_value(event, "DTEND"))
        if end is None:
            duration = _dt_value(event, "DURATION")
            if duration is not None:
                end = start + duration
            else:
                end = start + dt.timedelta(days=1) if not isinstance(start, dt.datetime) else start
        if isinstance(start, dt.datetime) != isinstance(end, dt.datetime):
            end = start + (dt.timedelta(days=1) if not isinstance(start, dt.datetime) else dt.timedelta(hours=1))
        return start, end

    def occurrences(self, first: dt.date, last: dt.date) -> list[Occurrence]:
        """Every occurrence touching the days first..last (inclusive)."""
        range_start = dt.datetime.combine(first, dt.time(), LOCAL_TZ)
        range_end = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(), LOCAL_TZ)
        out: list[Occurrence] = []
        for series in self._series():
            overridden = {_key(_normalize(_dt_value(o, "RECURRENCE-ID"))) for o in series.overrides}
            master = series.master
            if master is not None:
                start, end = self._bounds(master)
                if start is None:
                    continue
                if master.get("RRULE") is not None:
                    out.extend(self._expand(series, master, start, end, range_start, range_end, overridden))
                elif self._overlaps(start, end, range_start, range_end):
                    out.append(self._occurrence(series, master, start, end, False))
            for override in series.overrides:
                if str(override.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                start, end = self._bounds(override)
                if start is not None and self._overlaps(start, end, range_start, range_end):
                    rid = _normalize(_dt_value(override, "RECURRENCE-ID"))
                    out.append(self._occurrence(series, override, start, end, True, rid))
        out.sort(key=lambda o: (not o.all_day, o.start_dt(), o.title.lower()))
        return out

    @staticmethod
    def _overlaps(start, end, range_start, range_end) -> bool:
        s, e = as_local_datetime(start), as_local_datetime(end)
        if e <= s:
            return range_start <= s < range_end
        return s < range_end and e > range_start

    def _expand(self, series, master, start, end, range_start, range_end, overridden):
        all_day = not isinstance(start, dt.datetime)
        duration = end - start
        anchor = dt.datetime.combine(start, dt.time()) if all_day else start
        rules = master.get("RRULE")
        rules = rules if isinstance(rules, list) else [rules]
        exdates = set()
        raw_ex = master.get("EXDATE")
        for group in (raw_ex if isinstance(raw_ex, list) else [raw_ex] if raw_ex is not None else []):
            for item in group.dts:
                exdates.add(_key(_normalize(item.dt)))
        lo = range_start - (duration if not all_day else dt.timedelta(days=duration.days or 1))
        hi = range_end
        if all_day:
            lo, hi = lo.replace(tzinfo=None), hi.replace(tzinfo=None)
        else:
            lo, hi = lo.astimezone(anchor.tzinfo), hi.astimezone(anchor.tzinfo)
        found = []
        for rule in rules:
            text = rule.to_ical().decode()
            if all_day:
                # An all-day series has a floating anchor, so UNTIL must be floating too.
                text = ";".join(p[:-1] if p.startswith("UNTIL=") and p.endswith("Z") else p for p in text.split(";"))
            try:
                rr = rrulestr("RRULE:" + text, dtstart=anchor)
                hits = rr.between(lo, hi, inc=True)
            except Exception:
                hits = [anchor] if lo <= anchor <= hi else []
            for hit in hits[:MAX_OCCURRENCES]:
                occ_start = hit.date() if all_day else hit
                key = _key(occ_start)
                if key in exdates or key in overridden:
                    continue
                found.append(self._occurrence(series, master, occ_start, occ_start + duration, True, occ_start))
        return found

    # -------------------------------------------------------------- writing
    def _write(self, path: Path, cal: ICalendar) -> None:
        if hasattr(cal, "add_missing_timezones"):
            try:
                cal.add_missing_timezones()
            except Exception:
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".ics")
        with os.fdopen(fd, "wb") as handle:
            handle.write(cal.to_ical())
        os.replace(tmp, path)
        self._cache.pop(path, None)

    @staticmethod
    def _stamp(event: IEvent) -> None:
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        for key in ("DTSTAMP", "LAST-MODIFIED"):
            if key in event:
                del event[key]
            event.add(key, now)
        seq = int(event.get("SEQUENCE", 0) or 0)
        if "SEQUENCE" in event:
            del event["SEQUENCE"]
        event.add("SEQUENCE", seq + 1)

    @staticmethod
    def _set(event: IEvent, key: str, value) -> None:
        if key in event:
            del event[key]
        if value not in (None, ""):
            event.add(key, value)

    # ------------------------------------------------------------- repeats
    @staticmethod
    def _rule(repeat: str, start, until: dt.date | None):
        parts = dict(REPEATS[repeat][1])
        if until is not None:
            if isinstance(start, dt.datetime):
                # With a zoned start, UNTIL must be UTC: the end of that day, locally.
                last = dt.datetime.combine(until, dt.time(23, 59, 59), start.tzinfo or LOCAL_TZ)
                parts["UNTIL"] = last.astimezone(dt.timezone.utc)
            else:
                parts["UNTIL"] = until
        return parts

    def _set_repeat(self, cal: ICalendar, event: IEvent, repeat: str | None, until: dt.date | None) -> None:
        """Apply a repeat choice to a series' master event. None or 'custom' keeps the rule."""
        if repeat in (None, CUSTOM_REPEAT):
            return
        for key in ("RRULE", "RDATE", "EXDATE"):
            if key in event and (key == "RRULE" or repeat == "none"):
                del event[key]
        uid = _text(event, "UID")
        if repeat == "none":
            # No longer repeating: one-off changes to single occurrences go too.
            cal.subcomponents = [c for c in cal.subcomponents if not (
                c.name == "VEVENT" and _text(c, "UID") == uid and c.get("RECURRENCE-ID") is not None)]
            return
        start, _ = self._bounds(event)
        event.add("RRULE", self._rule(repeat, start, until))

    def repeat_of(self, occ: Occurrence) -> tuple[str, dt.date | None]:
        """The repeat choice an event's series matches, and its end date."""
        if not occ.recurring:
            return "none", None
        master = self._find(self._load_file(occ.path), occ, master=True)
        rule = master.get("RRULE") if master is not None else None
        if rule is None or isinstance(rule, list):
            return CUSTOM_REPEAT, None
        rule = dict(rule)
        until = rule.pop("UNTIL", [None])[0]
        if isinstance(until, dt.datetime):
            until = (until.astimezone(LOCAL_TZ) if until.tzinfo else until).date()
        norm = {k: [str(v).upper() for v in vals] for k, vals in rule.items()}
        norm.pop("WKST", None)
        if norm.get("INTERVAL") == ["1"]:
            norm.pop("INTERVAL")
        for key, (_, parts) in REPEATS.items():
            if not parts:
                continue
            want = {k: [str(x).upper() for x in (v if isinstance(v, list) else [v])] for k, v in parts.items()}
            if norm == want:
                return key, until
        return CUSTOM_REPEAT, until

    def add(self, calendar: str, title: str, start, end, location: str = "", notes: str = "",
            repeat: str = "none", until: dt.date | None = None, reminder: dt.timedelta | None = None) -> str:
        uid = f"{uuid.uuid4()}@calvim"
        cal = ICalendar()
        cal.add("PRODID", "-//calvim//EN")
        cal.add("VERSION", "2.0")
        event = IEvent()
        event.add("UID", uid)
        event.add("SUMMARY", title)
        event.add("DTSTART", start)
        event.add("DTEND", end)
        self._set(event, "LOCATION", location)
        self._set(event, "DESCRIPTION", notes)
        if repeat != "none":
            event.add("RRULE", self._rule(repeat, start, until))
        if reminder is not None and isinstance(start, dt.datetime):
            self._set_reminder(event, reminder, title)
        self._stamp(event)
        cal.add_component(event)
        self._write(self.root / calendar / f"{uid.split('@')[0]}.ics", cal)
        return uid

    def _load_file(self, path: Path) -> ICalendar:
        return ICalendar.from_ical(path.read_bytes())

    def _find(self, cal: ICalendar, occ: Occurrence, master: bool) -> IEvent | None:
        for event in cal.walk("VEVENT"):
            if _text(event, "UID") != occ.uid:
                continue
            rid = event.get("RECURRENCE-ID")
            if master and rid is None:
                return event
            if not master and rid is not None and occ.recurrence_id is not None \
                    and _key(_normalize(rid.dt)) == _key(occ.recurrence_id):
                return event
        return None

    def update(self, occ: Occurrence, title: str, start, end, location: str, notes: str,
               repeat: str | None = None, until: dt.date | None = None, reminder=KEEP) -> None:
        """Edit an event. For a recurring event this edits the whole series,
        moving its time of day but keeping the series' own start date.
        ``repeat`` (a REPEATS key) changes how it repeats; None leaves that alone."""
        cal = self._load_file(occ.path)
        if occ.recurring:
            event = self._find(cal, occ, master=True)
        else:
            event = self._find(cal, occ, master=False) or self._find(cal, occ, master=True)
        if event is None:
            raise LookupError("event not found")
        if occ.recurring and event.get("RECURRENCE-ID") is None:
            old_start, _ = self._bounds(event)
            span = end - start
            if isinstance(start, dt.datetime) and isinstance(old_start, dt.datetime):
                start = dt.datetime.combine(old_start.astimezone(start.tzinfo).date(), start.timetz())
            elif isinstance(start, dt.datetime):
                start = dt.datetime.combine(old_start, start.timetz())
            else:
                start = old_start.date() if isinstance(old_start, dt.datetime) else old_start
            end = start + span
        self._set(event, "SUMMARY", title)
        self._set(event, "LOCATION", location)
        self._set(event, "DESCRIPTION", notes)
        for key in ("DTSTART", "DTEND", "DURATION"):
            if key in event:
                del event[key]
        event.add("DTSTART", start)
        event.add("DTEND", end)
        if event.get("RECURRENCE-ID") is None:
            self._set_repeat(cal, event, repeat, until)
        if reminder is not KEEP:
            self._set_reminder(event, reminder if isinstance(start, dt.datetime) else None, title)
        self._stamp(event)
        self._write(occ.path, cal)

    def update_one(self, occ: Occurrence, title: str, start, end, location: str, notes: str,
                   reminder=KEEP) -> None:
        """Change just this occurrence of a repeating event (the rest stay as they are)."""
        if not occ.recurring or occ.recurrence_id is None:
            return self.update(occ, title, start, end, location, notes, reminder=reminder)
        cal = self._load_file(occ.path)
        event = self._find(cal, occ, master=False)
        if event is None:
            master = self._find(cal, occ, master=True)
            if master is None:
                raise LookupError("event not found")
            event = IEvent()
            event.add("UID", occ.uid)
            event.add("RECURRENCE-ID", occ.recurrence_id)
            event.add("SEQUENCE", int(master.get("SEQUENCE", 0) or 0))
            cal.add_component(event)
        self._set(event, "SUMMARY", title)
        self._set(event, "LOCATION", location)
        self._set(event, "DESCRIPTION", notes)
        for key in ("DTSTART", "DTEND", "DURATION"):
            if key in event:
                del event[key]
        event.add("DTSTART", start)
        event.add("DTEND", end)
        if reminder is not KEEP:
            self._set_reminder(event, reminder if isinstance(start, dt.datetime) else None, title)
        self._stamp(event)
        self._write(occ.path, cal)

    def delete(self, occ: Occurrence, whole_series: bool = True) -> None:
        cal = self._load_file(occ.path)
        if occ.recurring and not whole_series:
            override = self._find(cal, occ, master=False)
            if override is not None:
                cal.subcomponents.remove(override)
            master = self._find(cal, occ, master=True)
            if master is not None and occ.recurrence_id is not None:
                master.add("EXDATE", occ.recurrence_id)
                self._stamp(master)
            self._write(occ.path, cal)
            return
        others = [c for c in cal.walk("VEVENT") if _text(c, "UID") != occ.uid]
        if not others:
            occ.path.unlink(missing_ok=True)
            self._cache.pop(occ.path, None)
            return
        cal.subcomponents = [c for c in cal.subcomponents
                             if not (c.name == "VEVENT" and _text(c, "UID") == occ.uid)]
        self._write(occ.path, cal)
