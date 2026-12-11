# calvim

A terminal calendar with vim keys, repeating events, and public and school
holidays. Events are kept on your computer as standard `.ics` files. On
[Omarchy](https://omarchy.org) it takes its colours from the current theme.

## Install

Needs Python 3.11 or newer. With [pipx](https://pipx.pypa.io) (or `uv tool install`):

```
pipx install git+https://github.com/hurricane-pinecone/calvim
```

Then run `calvim`.

## Keys

| Keys | Does |
|---|---|
| `h j k l` / arrows | day left / week down / week up / day right |
| `H` `L` (or `Ctrl-u` `Ctrl-d`) | previous / next month |
| `0` `$` | start / end of the week |
| `gg` `G` | first / last day of the month |
| `t` | today |
| a number, then `Enter` (or `G`) | that day of the month: `31` `Enter` is the 31st |
| a date, then `Enter` | jump there: `15 feb`, `15feb25`, `15 Feb 2025`, `15/2/25`, `feb 15`, `3-11-2031` (no year: the year on screen) |
| a number first (`3l`, `2L`) | repeat the move |
| `a` / `o` | add an event on the selected day |
| `Enter` / `Tab` / `i` | into the day's events (`j k` to choose) |
| `e` / `Enter` | edit the chosen event (a repeating one asks: only this one, or all) |
| `dd` | delete the chosen event (repeating events: this one or all) |
| `Esc` / `Tab` / `h` | back to the month |
| `kj` (typed quickly) | Escape, while typing in a form field or the `:` / `/` line |
| `/text`, `n`, `N` | search forward, next match, previous match |
| `:today` `:q`, `:2027-01-15`, `:fri` | commands, or jump to a date |
| `:holidays`, `:holidays AU-VIC`, `:holidays off`, `:holidays auto` | show or change the holiday region |
| `:school off` / `:school on` | hide or show school holidays |
| `?` | help |
| `q` | quit |

The event form works like vim. A new event starts typing its title; an edit
starts in normal mode.

| Keys (normal mode) | Does |
|---|---|
| `j` `k` (or arrows, Tab), `gg` `G` | choose a field |
| `i` / `a` | edit the field, cursor at the start / end |
| `cc` or `S` | clear the field and type a new value |
| `D` | clear the field |
| `Space` | toggle All day, or open the Repeat / Calendar menu (`j` `k` inside it, Enter picks) |
| `Enter` | save |
| `Esc` | cancel |

While editing a field, `Esc` or `kj` goes back to normal mode, and `Enter`
saves. Dates accept `today`, `tomorrow`, `fri`, `+3`, `+2w`, `24/12`
(day/month) or `2026-12-24`; times accept `9`, `930`, `9:30`, `2pm`, `noon`.

**Repeat** offers every day, every weekday, every week, every 2 weeks, every
month and every year, with an optional **Until** date (blank repeats forever).
Editing a repeating event asks whether to change only that occurrence or all
of them; "all" keeps the series' start date and can change or stop the
repeat. Repeat rules from imported `.ics` files that calvim has no choice for
are kept as they are.

## Mouse

| Click | Does |
|---|---|
| a day | select it |
| a day, twice | add an event on it |
| `‹` / `›` beside the month | previous / next month |
| an event in the right-hand panel | select it |
| an event, twice | edit it |

## Notifications

Timed events can remind you before they start. The form's **Remind me** box is
ticked for new events, 10 minutes before; type how long before as `10m`,
`2h`, `1h30m` or `1d` (up to 7 days), or untick it for no reminder. All-day
events don't have reminders. The day panel shows an event's reminder after its
time, like `09:00–09:15 · 10m`. Reminders are saved in the event's `.ics` file
as a standard alarm, so other calendar apps see them too.

Turn on the background job that sends them, once:

```
calvim notifications on       # or: off, status
```

It checks every minute whether calvim is open or not: a systemd user timer on
Linux, a launchd agent on macOS. If the computer was asleep when a reminder
was due, you're told on waking, as long as the event hasn't started. Set
`default_reminder = "15m"` in `~/.config/calvim/config.toml` to change what new
events start with.

## Holidays

Public holidays (and, where the data has them, school holidays) appear
automatically. The region comes from the system time zone, so
`Australia/Sydney` gives NSW, and nothing is looked up online. The data is
the [holidays](https://pypi.org/project/holidays/) library, covering about
170 countries and their states.

Public holiday dates are tinted in the month grid; school breaks are dimmed.
Holidays are read-only. `:holidays` shows the
region in use; set another with `:holidays AU-VIC` or `:holidays DE-BY`
(country code, then state), or turn them off with `:holidays off`. The choice
is saved in `~/.config/calvim/config.toml`.

## Where things live

| Path | What |
|---|---|
| `~/.local/share/calvim/calendars/` | events, one `.ics` file each (works with khal too) |
| `~/.config/calvim/config.toml` | settings: holiday region, default reminder |
| `~/.local/state/calvim/notified.json` | which notifications were already sent |

On Omarchy, colours come from the current theme and change when it does.
Elsewhere calvim uses a dark palette of its own.

## Limits

- Only the common repeat patterns can be made here (no "2nd Tuesday" or
  "every 3 days").
- No reminders or invitations.

## Tests

```
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python tests/test_store.py
.venv/bin/python tests/test_app.py
.venv/bin/python tests/test_notify.py
```

## Licence

MIT: see [LICENSE](LICENSE).
