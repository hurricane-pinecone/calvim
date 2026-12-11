"""Notification checks, with sending stubbed out. Run: python3 tests/test_notify.py"""
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
tmp = tempfile.mkdtemp()
for var in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ[var] = tmp

from calvim import notify  # noqa: E402
from calvim.store import LOCAL_TZ, Store  # noqa: E402

failures = 0


def check(name, cond):
    global failures
    print(("ok   " if cond else "FAIL ") + name)
    failures += not cond


sent = []
notify.send = lambda title, body: sent.append((title, body)) or True
store = Store()
M10, H2 = dt.timedelta(minutes=10), dt.timedelta(hours=2)
at = lambda h, m, day=1: dt.datetime(2027, 3, day, h, m, tzinfo=LOCAL_TZ)
store.add("personal", "Dentist <Dr Lee>", at(14, 0), at(15, 0), "Main St", reminder=M10)
store.add("personal", "No reminder", at(14, 0), at(15, 0))
store.add("personal", "Flight", at(16, 0), at(18, 0), reminder=H2)
store.add("personal", "All day thing", dt.date(2027, 3, 1), dt.date(2027, 3, 2))
monday = dt.datetime(2027, 2, 22, 14, 0, tzinfo=LOCAL_TZ)
store.add("personal", "Weekly", monday, monday + dt.timedelta(hours=1), repeat="weekly", reminder=M10)

raw = next(p for p in store.root.rglob("*.ics") if "Main St" in p.read_text()).read_text()
check("saved as a standard alarm", "BEGIN:VALARM" in raw and "TRIGGER:-PT10M" in raw)

check("nothing at 13:40", notify.check(at(13, 40)) == 0 and sent == [])
check("13:50: the two 14:00 events with reminders", notify.check(at(13, 50)) == 2
      and sorted(t for t, _ in sent) == ["Dentist <Dr Lee>", "Weekly"])
dentist = [b for t, b in sent if t.startswith("Dentist")][0]
check("message says when and where", dentist == "In 10 minutes · 14:00–15:00\nMain St")
check("no reminder, no notification", all(t != "No reminder" for t, _ in sent))
sent.clear()
check("not sent twice", notify.check(at(13, 51)) == 0)
check("2h reminder at 14:00", notify.check(at(14, 0)) == 1 and sent[0] == ("Flight", "In 2 hours · 16:00–18:00"))
sent.clear()
check("next week's occurrence notifies", notify.check(at(13, 50, 8)) == 1 and sent[0][0] == "Weekly")

# Asleep through the reminder: told on waking, if the event is still ahead
store.add("personal", "Missed while asleep", at(10, 0, 2), at(11, 0, 2), reminder=H2)
sent.clear()
check("woke 30 min before: still told", notify.check(at(9, 30, 2)) == 1 and sent[0][1].startswith("In 30 minutes"))
store.add("personal", "Long gone", at(8, 0, 3), at(9, 0, 3), reminder=M10)
check("woke after it started: nothing", notify.check(at(8, 5, 3)) == 0)

# One occurrence edited: keeps the series' reminder, or drops it if turned off
occs = [o for o in store.occurrences(dt.date(2027, 3, 15), dt.date(2027, 3, 22)) if o.title == "Weekly"]
check("series reminder on each occurrence", [o.reminder for o in occs] == [M10, M10])
store.update_one(occs[0], "Weekly (moved)", occs[0].start_dt() + dt.timedelta(hours=1), occs[0].end_dt() + dt.timedelta(hours=1), "", "")
store.update_one(occs[1], "Weekly (quiet)", occs[1].start_dt(), occs[1].end_dt(), "", "", reminder=None)
after = {o.title: o.reminder for o in store.occurrences(dt.date(2027, 3, 15), dt.date(2027, 3, 22)) if o.title.startswith("Weekly")}
check("moved occurrence keeps the reminder; quiet one has none", after == {"Weekly (moved)": M10, "Weekly (quiet)": None})

# Default for new events, from config
(Path(tmp) / "calvim").mkdir(exist_ok=True)
(Path(tmp) / "calvim/config.toml").write_text('default_reminder = "1h30m"\n')
check("default_reminder = 1h30m", notify.default_reminder() == dt.timedelta(minutes=90))

print("\nall passed" if not failures else f"\n{failures} failed")
sys.exit(1 if failures else 0)
