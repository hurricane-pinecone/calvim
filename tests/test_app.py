"""Drives the UI headless. Run: python3 tests/test_app.py"""
import asyncio
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
tmp = tempfile.mkdtemp()
os.environ["XDG_DATA_HOME"] = tmp
os.environ["XDG_CONFIG_HOME"] = tmp

(Path(tmp) / "calvim").mkdir()
(Path(tmp) / "calvim/config.toml").write_text('holidays = "off"\n')  # keeps these checks date-independent

from calvim.app import CalvimApp, EventForm  # noqa: E402

failures = 0


def check(name, cond):
    global failures
    print(("ok   " if cond else "FAIL ") + name)
    failures += not cond


async def main():
    app = CalvimApp()
    today = dt.date.today()
    async with app.run_test(size=(140, 44)) as pilot:
        await pilot.press("l", "l")
        check("l moves a day", app.selected == today + dt.timedelta(days=2))
        await pilot.press("3", "h")
        check("count 3h", app.selected == today - dt.timedelta(days=1))
        await pilot.press("t", "j")
        check("j moves a week", app.selected == today + dt.timedelta(days=7))
        await pilot.press("t", "L")
        check("L next month", app.selected.month == (today.month % 12) + 1)
        await pilot.press("g", "g")
        check("gg first of month", app.selected.day == 1)
        await pilot.press("G")
        check("G last of month", (app.selected + dt.timedelta(days=1)).day == 1)
        await pilot.press("t", "3", "1", "enter")
        check("31 Enter jumps to the 31st", app.selected == today.replace(day=31) if today.month in (1,3,5,7,8,10,12) else "has" in app.message)
        await pilot.press("t", "L", "5", "enter")
        check("5 Enter in next month", app.selected.day == 5 and app.selected.month == (today.month % 12) + 1)
        await pilot.press("1", "5", "G")
        check("15G jumps to the 15th", app.selected.day == 15)
        await pilot.press("2", "0", "g", "g")
        check("20gg jumps to the 20th", app.selected.day == 20)
        await pilot.press("t", "L", "L", "L")
        month = app.selected
        await pilot.press("3", "2", "enter")
        check("32 Enter refused", app.selected == month and "days" in app.message)
        # Typed dates: a number, then anything that isn't a move
        async def jump(*keys):
            await pilot.press("t", *keys, "enter")
            await pilot.pause()
            return app.selected
        y = today.year
        check("15 feb", await jump(*"15 feb") == dt.date(y, 2, 15))
        check("15feb25", await jump(*"15feb25") == dt.date(2025, 2, 15))
        check("15 Feb 2025", await jump(*"15 Feb 2025") == dt.date(2025, 2, 15))
        check("15/2/25", await jump(*"15/2/25") == dt.date(2025, 2, 15))
        check("3-11-2031", await jump(*"3-11-2031") == dt.date(2031, 11, 3))
        check("1st march", await jump(*"1st march") == dt.date(y, 3, 1))
        check("15jan (after 15j)", await jump(*"15jan26") == dt.date(2026, 1, 15))
        check("4 jul", await jump(*"4 jul") == dt.date(y, 7, 4))
        await pilot.press("t", "2", "j")
        await pilot.pause()
        check("2j still moves 2 weeks", app.selected == today + dt.timedelta(days=14))
        await pilot.press("t", "3", "l")
        check("3l still moves", app.selected == today + dt.timedelta(days=3))
        await pilot.press("t", *"15 fe", "backspace", "backspace", "backspace", "escape")
        await pilot.pause()
        check("backspace and Esc cancel a typed date", app.selected == today and app.count == "")
        check("31 feb refused", await jump(*"31 feb") == today and "Not a date" in app.message)
        check(":15feb25 works too", await jump(":", *"15feb25") == dt.date(2025, 2, 15))
        from calvim.app import DayCell
        cells = list(app.query(DayCell))
        await pilot.press("t")
        target = cells[17].date  # a day in the middle of the month
        await pilot.click(cells[17], offset=(3, 2))
        await pilot.pause()
        check("clicking a day selects it", app.selected == target)
        target = cells[41].date  # in next month's spill-over row
        await pilot.click(cells[41], offset=(3, 2))
        await pilot.pause()
        check("clicking a spill-over day goes to that month", app.selected == target and app.selected.month == target.month)
        await pilot.press("enter")
        await pilot.click(cells[10], offset=(3, 2))
        await pilot.pause()
        check("clicking leaves the event list", not app.focus_list)
        # Month arrows and agenda clicks
        await pilot.press("t")
        await pilot.click("#next-month")
        await pilot.pause()
        check("› goes forward a month", app.selected.month == (today.month % 12) + 1)
        await pilot.click("#prev-month")
        await pilot.click("#prev-month")
        await pilot.pause()
        check("‹ goes back a month", app.selected.month == (today.month - 2) % 12 + 1)
        await pilot.press("t")
        await pilot.pause()
        check("no Google text in the header", "Google" not in str(app.query_one("#top").render()) and not app.query("#sync-status"))
        await pilot.press("t")
        await pilot.press(*"a", *"First", "enter")
        await pilot.pause()
        app.store.add("personal", "Second", dt.datetime.combine(today, dt.time(15), app.store.occurrences(today, today)[0].start_dt().tzinfo),
                      dt.datetime.combine(today, dt.time(16), app.store.occurrences(today, today)[0].start_dt().tzinfo))
        app.reload()
        await pilot.pause()
        agenda = app.query_one("#agenda")
        rows = agenda.rows
        check("agenda knows where each event is drawn", len(rows) == 2)
        # Click the second event's title line (padding: 1 row, 2 columns)
        await pilot.click("#agenda", offset=(4, rows[1][0] + 2))
        await pilot.pause()
        check("clicking an event selects it", app.focus_list and app.list_index == 1)
        await pilot.double_click("#agenda", offset=(4, rows[0][0] + 1))
        await pilot.pause()
        check("double-clicking an event edits it", isinstance(app.screen, EventForm) and app.screen.query_one("#title").value == "First")
        await pilot.press("escape")
        await pilot.pause()
        check("saving or cancelling returns to the app", not isinstance(app.screen, EventForm))
        await pilot.press("escape", "l")
        cells = list(app.query(DayCell))
        cell = next(c for c in cells if c.date == app.selected)
        await pilot.double_click(cell, offset=(3, 2))
        await pilot.pause()
        check("double-clicking a day adds an event there", isinstance(app.screen, EventForm)
              and app.screen.query_one("#date").value == (today + dt.timedelta(days=1)).isoformat())
        await pilot.press("escape", "escape")
        await pilot.pause()
        for occ in app.store.occurrences(today, today):
            app.store.delete(occ)
        app.reload()
        await pilot.press("t", "$")
        check("$ end of week (Sunday)", app.selected.weekday() == 6)
        await pilot.press("0")
        check("0 start of week (Monday)", app.selected.weekday() == 0)

        # Add an event through the form
        await pilot.press("t", "a")
        check("a opens form", isinstance(app.screen, EventForm))
        await pilot.press(*"Coffee with Sam")
        await pilot.press("tab", "ctrl+a")
        await pilot.press("tab")
        app.screen.query_one("#start").value = "10:30"
        app.screen.query_one("#end").value = "11:15"
        await pilot.press("enter")
        await pilot.pause()
        events = app.day_events(today)
        check("event added today", [e.title for e in events] == ["Coffee with Sam"])
        check("times saved", events and events[0].start_dt().strftime("%H:%M-") + events[0].end_dt().strftime("%H:%M") == "10:30-11:15")

        # Bad time shows an error and keeps the form open
        await pilot.press("a")
        await pilot.press(*"Broken")
        app.screen.query_one("#start").value = "25:99"
        await pilot.press("enter")
        await pilot.pause()
        check("invalid time keeps form open", isinstance(app.screen, EventForm))
        check("error shown", "can't read time" in str(app.screen.query_one("#error").render()).lower())
        await pilot.press("escape", "escape")
        await pilot.pause()
        check("esc, esc cancels", not isinstance(app.screen, EventForm) and len(app.day_events(today)) == 1)

        # Into the list, edit
        await pilot.press("enter")
        check("enter focuses list", app.focus_list)
        await pilot.press("e")
        await pilot.pause()
        check("e opens edit", isinstance(app.screen, EventForm))
        app.screen.query_one("#title").value = "Coffee with Sam & Alex"
        await pilot.press("enter")
        await pilot.pause()
        check("edit saved", [e.title for e in app.day_events(today)] == ["Coffee with Sam & Alex"])
        check("after saving, back on the month", not app.focus_list)

        # Search from another month
        await pilot.press("escape", "H", "H", "/")
        await pilot.press(*"alex", "enter")
        await pilot.pause()
        check("search jumps to event", app.selected == today and app.focus_list)

        # Command line date jump
        await pilot.press("escape", ":")
        await pilot.press(*"2027-03-15", "enter")
        await pilot.pause()
        check(":date jumps", app.selected == dt.date(2027, 3, 15))
        await pilot.press(":", *"today", "enter")
        await pilot.pause()

        # Delete with dd + confirm
        await pilot.press("enter", "d", "d")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        check("dd + y deletes", app.day_events(today) == [])

        # Holidays: turn on a fixed region and look at Christmas
        await pilot.press(":", *"holidays au-nsw", "enter")
        await pilot.pause()
        check(":holidays sets region", app.holidays.region == "AU-NSW")
        xmas = [o.title for o in app.day_events(dt.date(2026, 12, 25))]
        check("Christmas Day shown", "Christmas Day" in xmas)
        check("school break is one span", "Summer school holidays" in xmas
              and [o for o in app.day_events(dt.date(2027, 1, 10)) if o.title == "Summer school holidays"][0].start == dt.date(2026, 12, 18))
        await pilot.press(":", *"2026-12-25", "enter", "enter", "e")
        await pilot.pause()
        check("holidays can't be edited", not isinstance(app.screen, EventForm) and "built in" in app.message)
        await pilot.press("escape", "/", *"australia day", "enter")
        await pilot.pause()
        check("search finds holidays", app.selected == dt.date(2027, 1, 26))
        await pilot.press(":", *"school off", "enter")
        await pilot.pause()
        check(":school off hides breaks", [o.title for o in app.day_events(dt.date(2027, 1, 10))] == [])
        await pilot.press(":", *"holidays xx", "enter")
        await pilot.pause()
        check("bad region refused", "can't use" in app.message.lower() and app.holidays.region == "AU-NSW")
        await pilot.press(":", *"holidays off", "enter")
        await pilot.pause()
        check(":holidays off", app.day_events(dt.date(2026, 12, 25)) == [])
        await pilot.press(":", *"today", "enter")
        await pilot.pause()

        # kj acts as Escape in the form and on the command line
        await pilot.press("a", *"Lunck", "j")
        await pilot.pause()
        form = app.screen
        check("kj leaves insert mode", isinstance(form, EventForm) and not isinstance(form.focused, type(form.query_one("#title")))
              and form.query_one("#title").value == "Lunc")
        await pilot.press("a", *"h", "escape")
        await pilot.pause()
        check("a appends, Esc back to normal", form.query_one("#title").value == "Lunch" and "NORMAL" in str(form.query_one("#mode").render()))
        await pilot.press("j", "j", "c", "c", *"1pm", "k", "j")
        await pilot.pause()
        check("j j cc changes Start", form.query_one("#start").value == "1pm" and form.current == 2)
        await pilot.press("j", "j", "space")
        await pilot.pause()
        check("space toggles All day", form.query_one("#all_day").value and form.query_one("#start").disabled)
        await pilot.press("space", "k", "k", "i", "0", "escape")
        await pilot.pause()
        check("k k i inserts at start of Start", form.query_one("#start").value == "01pm")
        await pilot.press("G")
        await pilot.pause()
        check("G goes to the last field", form.fields()[form.current].id == "notes")
        await pilot.press("g", "g", *"jjjjjjj", "space")
        await pilot.pause()
        rep = form.query_one("#repeat")
        check("repeat menu opens from normal mode", rep.expanded)
        await pilot.press("j", "j", "j", "enter")
        await pilot.pause()
        check("j in the menu picks Every week", rep.value == "weekly" and not rep.expanded
              and "NORMAL" in str(form.query_one("#mode").render()))
        await pilot.press("escape")
        await pilot.pause()
        check("Esc in normal mode cancels", not isinstance(app.screen, EventForm))
        await pilot.press(":", "k", "j")
        await pilot.pause()
        check("kj closes the command line", not app.query_one("#command").display)
        await pilot.press("a", *"Book", "enter")
        await pilot.pause()
        check("'k' then other letters still types", [e.title for e in app.day_events(today)] == ["Book"])
        await pilot.press("enter", "d", "d", "y")
        await pilot.pause()

        # A weekly event, then edit one occurrence, then the series
        await pilot.press("a", *"Climbing")
        app.screen.query_one("#repeat").value = "weekly"
        await pilot.pause()
        until = app.screen.query_one("#until")
        check("until enabled once repeating", not until.disabled)
        until.value = (today + dt.timedelta(days=21)).isoformat()
        await pilot.press("enter")
        await pilot.pause()
        days = [today + dt.timedelta(days=7 * i) for i in range(5)]
        check("weekly shows 4 times", [bool(app.day_events(d)) for d in days] == [True, True, True, True, False])
        await pilot.press("j", "enter", "e")
        await pilot.pause()
        check("edit asks this one or all", type(app.screen).__name__ == "Confirm")
        await pilot.press("o")
        await pilot.pause()
        check("only-this-one form has no repeat", isinstance(app.screen, EventForm) and not app.screen.query("#repeat"))
        app.screen.query_one("#title").value = "Climbing (gym closed?)"
        await pilot.press("enter")
        await pilot.pause()
        check("only that week changed", [e.title for e in app.day_events(days[1])] == ["Climbing (gym closed?)"]
              and [e.title for e in app.day_events(days[2])] == ["Climbing"])
        await pilot.press("escape", "j", "enter", "e", "a")
        await pilot.pause()
        check("series form shows repeat", isinstance(app.screen, EventForm) and app.screen.query_one("#repeat").value == "weekly")
        app.screen.query_one("#repeat").value = "none"
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
        check("stop repeating", bool(app.day_events(today)) and not any(app.day_events(d) for d in days[1:]))
        await pilot.press("escape", "t", "enter", "d", "d", "y")
        await pilot.pause()

        # Remind me: on by default at 10m, timed events only, editable as 10m / 2h
        await pilot.press("t", "a")
        await pilot.pause()
        form = app.screen
        check("Remind me ticked, 10m", form.query_one("#remind_on").value and form.query_one("#remind").value == "10m")
        await pilot.press(*"Standup", "escape", "j", "j", "j", "j", "space")
        await pilot.pause()
        check("All day disables Remind me", form.query_one("#remind_on").disabled and form.query_one("#remind").disabled)
        await pilot.press("space", "j", "j", "c", "c", *"2h", "escape")
        await pilot.pause()
        check("cc on the reminder field", form.query_one("#remind").value == "2h")
        await pilot.press("enter")
        await pilot.pause()
        saved = [e for e in app.day_events(today) if e.title == "Standup"]
        check("saved with a 2h reminder", saved and saved[0].reminder == dt.timedelta(hours=2))
        check("agenda shows it", "· 2h" in str(app.query_one("#agenda").render()))
        await pilot.press("enter", "e")
        await pilot.pause()
        form = app.screen
        check("edit shows the reminder", form.query_one("#remind").value == "2h" and form.query_one("#remind_on").value)
        form.query_one("#remind").value = "abc"
        await pilot.press("enter")
        await pilot.pause()
        check("bad reminder refused", isinstance(app.screen, EventForm) and "reminder" in str(form.query_one("#error").render()).lower())
        form.query_one("#remind_on").value = False
        await pilot.pause()
        check("unticking disables the time", form.query_one("#remind").disabled)
        await pilot.press("enter")
        await pilot.pause()
        check("reminder removed", [e.reminder for e in app.day_events(today) if e.title == "Standup"] == [None])
        await pilot.press("enter", "d", "d", "y")
        await pilot.pause()

        await pilot.press("?")
        await pilot.pause()
        check("? opens help", type(app.screen).__name__ == "HelpScreen")
        await pilot.press("x")
        await pilot.press("q")
    check("q quits", app.return_code in (0, None))


asyncio.run(main())
print("\nall passed" if not failures else f"\n{failures} failed")
sys.exit(1 if failures else 0)
