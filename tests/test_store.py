"""Store and parsing checks. Run: python3 tests/test_store.py"""
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
tmp = tempfile.mkdtemp()
os.environ["XDG_DATA_HOME"] = tmp

from calvim.parse import parse_date, parse_time  # noqa: E402
from calvim.store import LOCAL_TZ, Store  # noqa: E402

failures = 0


def check(name, cond):
    global failures
    print(("ok   " if cond else "FAIL ") + name)
    failures += not cond


store = Store(Path(tmp) / "calvim/calendars")
day = dt.date(2026, 12, 15)

# Timed and all-day events
uid = store.add("personal", "Dentist", dt.datetime(2026, 12, 15, 9, 30, tzinfo=LOCAL_TZ),
                dt.datetime(2026, 12, 15, 10, 30, tzinfo=LOCAL_TZ), "Main St", "bring card")
store.add("personal", "Holiday", day, day + dt.timedelta(days=3))
occ = store.occurrences(day, day)
check("timed + all-day shown", sorted(o.title for o in occ) == ["Dentist", "Holiday"])
check("all-day first", occ[0].title == "Holiday")
check("all-day spans 3 days", [o.title for o in store.occurrences(dt.date(2026, 12, 17), dt.date(2026, 12, 17))] == ["Holiday"])
check("all-day ends exclusive", not store.occurrences(dt.date(2026, 12, 18), dt.date(2026, 12, 18)))
dentist = [o for o in occ if o.title == "Dentist"][0]
check("time kept", dentist.start_dt().strftime("%H:%M") == "09:30" and dentist.location == "Main St")
raw = dentist.path.read_text()
check("written with TZID", "TZID=" in raw and "VTIMEZONE" in raw)

# Edit
store.update(dentist, "Dentist (moved)", dt.datetime(2026, 12, 16, 14, 0, tzinfo=LOCAL_TZ),
             dt.datetime(2026, 12, 16, 15, 0, tzinfo=LOCAL_TZ), "", "")
moved = [o for o in store.occurrences(dt.date(2026, 12, 16), dt.date(2026, 12, 16)) if o.uid == dentist.uid]
check("edit moves event", [o.title for o in moved] == ["Dentist (moved)"] and moved[0].location == "")
check("SEQUENCE bumped", "SEQUENCE:2" in moved[0].path.read_text())

# Delete removes the file
store.delete(moved[0])
check("delete removes file", not moved[0].path.exists())

# A Google-style recurring event: weekly, in another zone, with an exception and a cancelled one
g = Path(tmp) / "calvim/calendars/me@gmail.com"
g.mkdir()
(g / "displayname").write_text("me@gmail.com")
(g / "color").write_text("#039be5")
(g / "standup.ics").write_text("""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Google Inc//Google Calendar 70.9054//EN
BEGIN:VEVENT
UID:standup@google.com
DTSTART;TZID=America/New_York:20261130T170000
DTEND;TZID=America/New_York:20261130T171500
RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20270201T000000Z
EXDATE;TZID=America/New_York:20261214T170000
SUMMARY:Standup
END:VEVENT
BEGIN:VEVENT
UID:standup@google.com
RECURRENCE-ID;TZID=America/New_York:20261221T170000
DTSTART;TZID=America/New_York:20261221T180000
DTEND;TZID=America/New_York:20261221T181500
SUMMARY:Standup (late)
END:VEVENT
END:VCALENDAR
""")
dec = store.occurrences(dt.date(2026, 12, 1), dt.date(2026, 12, 31))
stand = [o for o in dec if o.uid == "standup@google.com"]
starts = [o.start_dt().strftime("%m-%d %H:%M") for o in stand]
print("     standups:", starts)
check("NY 17:00 Monday = Sydney Tue 09:00 (DST)", "12-01 09:00" in starts)
check("EXDATE skipped (Dec 14 NY)", "12-15 09:00" not in starts)
check("override replaces occurrence", "12-22 10:00" in starts and "12-22 09:00" not in starts)
check("override title", any(o.title == "Standup (late)" for o in stand))
cals = store.calendars()
check("remote calendar first, with color", cals[0].id == "me@gmail.com" and cals[0].color == "#039be5")

# Delete one occurrence -> EXDATE
first = [o for o in stand if o.start_dt().strftime("%m-%d") == "12-08"][0]
store.delete(first, whole_series=False)
after = [o.start_dt().strftime("%m-%d") for o in store.occurrences(dt.date(2026, 12, 1), dt.date(2026, 12, 31))
         if o.uid == "standup@google.com"]
check("delete one occurrence", "12-08" not in after and "12-01" in after)

# All-day recurring (birthday) with UNTIL in UTC
(g / "bday.ics").write_text("""BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:bday@google.com
DTSTART;VALUE=DATE:20200310
DTEND;VALUE=DATE:20200311
RRULE:FREQ=YEARLY;UNTIL=20300101T000000Z
SUMMARY:Birthday
END:VEVENT
END:VCALENDAR
""")
b = store.occurrences(dt.date(2027, 3, 10), dt.date(2027, 3, 10))
check("yearly all-day", [o.title for o in b] == ["Birthday"] and b[0].all_day)

# Repeating events written by calvim
mon = dt.datetime(2027, 2, 1, 18, 0, tzinfo=LOCAL_TZ)  # a Monday
uid = store.add("personal", "Yoga", mon, mon + dt.timedelta(hours=1), repeat="weekly", until=dt.date(2027, 2, 22))
feb = [o for o in store.occurrences(dt.date(2027, 2, 1), dt.date(2027, 3, 31)) if o.uid == uid]
check("weekly until 22 Feb: 4 times", [o.start_dt().day for o in feb] == [1, 8, 15, 22])
check("until stored in UTC", "UNTIL=20270222T" in feb[0].path.read_text() and "Z" in feb[0].path.read_text().split("UNTIL=")[1][:17])
check("repeat_of reads it back", store.repeat_of(feb[0]) == ("weekly", dt.date(2027, 2, 22)))

# Only this one: an override moves the 15th, the others stay
third = feb[2]
store.update_one(third, "Yoga (late)", third.start_dt() + dt.timedelta(hours=1), third.end_dt() + dt.timedelta(hours=1), "", "")
feb = [o for o in store.occurrences(dt.date(2027, 2, 1), dt.date(2027, 3, 31)) if o.uid == uid]
check("one occurrence moved", [(o.start_dt().day, o.start_dt().hour, o.title) for o in feb]
      == [(1, 18, "Yoga"), (8, 18, "Yoga"), (15, 19, "Yoga (late)"), (22, 18, "Yoga")])
moved = feb[2]
store.update_one(moved, "Yoga (later)", moved.start_dt(), moved.end_dt(), "", "")
check("editing the override again keeps one", sum(o.start_dt().day == 15 for o in
      store.occurrences(dt.date(2027, 2, 1), dt.date(2027, 3, 31)) if o.uid == uid) == 1)

# Whole series: change time and rule
store.update(feb[1], "Yoga", dt.datetime(2027, 2, 8, 7, 0, tzinfo=LOCAL_TZ), dt.datetime(2027, 2, 8, 8, 0, tzinfo=LOCAL_TZ),
             "", "", repeat="weekdays", until=dt.date(2027, 2, 5))
w = [o for o in store.occurrences(dt.date(2027, 1, 25), dt.date(2027, 3, 31)) if o.uid == uid and o.title == "Yoga"]
check("series becomes weekdays at 7am from its own start", [(o.start_dt().day, o.start_dt().hour) for o in w]
      == [(1, 7), (2, 7), (3, 7), (4, 7), (5, 7)])
check("repeat_of weekdays", store.repeat_of(w[0])[0] == "weekdays")

# Stop repeating: one event left, overrides gone
store.update(w[0], "Yoga", w[0].start_dt(), w[0].end_dt(), "", "", repeat="none")
left = [o for o in store.occurrences(dt.date(2027, 1, 1), dt.date(2027, 12, 31)) if o.uid == uid]
check("repeat none leaves one event", len(left) == 1 and not left[0].recurring and "RRULE" not in left[0].path.read_text())

# Make a one-off repeat; all-day yearly; Google custom rule is kept
store.update(left[0], "Yoga", left[0].start_dt(), left[0].end_dt(), "", "", repeat="fortnightly")
fn = [o.start_dt().day for o in store.occurrences(dt.date(2027, 2, 1), dt.date(2027, 2, 28)) if o.uid == uid]
check("one-off made fortnightly", fn == [1, 15])
an = store.add("personal", "Anniversary", dt.date(2027, 4, 3), dt.date(2027, 4, 4), repeat="yearly")
check("all-day yearly", len([o for o in store.occurrences(dt.date(2027, 1, 1), dt.date(2030, 12, 31)) if o.uid == an]) == 4)
stand = [o for o in store.occurrences(dt.date(2026, 12, 1), dt.date(2026, 12, 31)) if o.uid == "standup@google.com"][0]
check("Google rule with UNTIL on Mondays reads as weekly", store.repeat_of(stand)[0] in ("weekly", "custom"))
store.update(stand, "Standup", stand.start_dt(), stand.end_dt(), "", "", repeat="custom")
check("custom rule kept", "RRULE:FREQ=WEEKLY;UNTIL=20270201T000000Z;BYDAY=MO" in stand.path.read_text().replace("\r", "")
      or "BYDAY=MO" in stand.path.read_text())

# Parsing
today = dt.date(2026, 12, 12)  # a Saturday
check("parse tomorrow", parse_date("tomorrow", today) == dt.date(2026, 12, 13))
check("parse fri", parse_date("fri", today) == dt.date(2026, 12, 18))
check("parse 24/12", parse_date("24/12", today) == dt.date(2026, 12, 24))
check("parse +2w", parse_date("+2w", today) == dt.date(2026, 12, 26))
check("parse 2pm", parse_time("2pm") == dt.time(14, 0))
check("parse 930", parse_time("930") == dt.time(9, 30))
check("parse 12am", parse_time("12am") == dt.time(0, 0))
for bad in ("25:00", "13pm", "lunch"):
    try:
        parse_time(bad)
        check(f"reject {bad}", False)
    except ValueError:
        check(f"reject {bad}", True)

print("\nall passed" if not failures else f"\n{failures} failed")
sys.exit(1 if failures else 0)
