"""calvim: a terminal calendar with vim keys."""

from __future__ import annotations

import calendar
import datetime as dt
import os
import time
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Grid, Horizontal, Vertical
from textual.binding import Binding
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Checkbox, Input, Label, Select, Static
from textual.widgets._select import SelectOverlay

from . import holidays_src
from .config import CONFIG_FILE, load_config, save_config  # noqa: F401
from .notify import default_reminder
from .parse import format_duration, format_time, parse_date, parse_duration, parse_time
from .store import CUSTOM_REPEAT, LOCAL_CALENDAR, LOCAL_TZ, REPEATS, CalendarInfo, Occurrence, Store
from .theme import CALENDAR_HUES, colors_mtime, load_palette, textual_theme

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def clip(text: str, width: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"


def time_label(occ: Occurrence, day: dt.date) -> str:
    if occ.all_day:
        return "all day"
    start, end = occ.start_dt(), occ.end_dt()
    starts_today = start.date() == day
    ends_today = end.date() == day or (end.date() == day + dt.timedelta(days=1) and end.time() == dt.time())
    if starts_today and ends_today:
        return f"{format_time(start)}–{format_time(end)}" if end > start else format_time(start)
    if starts_today:
        return f"{format_time(start)}→"
    if ends_today:
        return f"→{format_time(end)}"
    return "all day"


# --------------------------------------------------------------- month grid
class DayCell(Static):
    def __init__(self) -> None:
        super().__init__(classes="day")
        self.date: dt.date | None = None
        self.events: list[Occurrence] = []
        self.today = False
        self.in_month = True

    def show(self, date: dt.date, events: list[Occurrence], *, in_month: bool, today: bool, selected: bool) -> None:
        # Redrawing a cell is the slow part of moving around, so skip cells
        # whose day, events and state haven't changed (most of them, most moves).
        state = (date, in_month, today, selected, self.app.palette.get("accent"),
                 tuple((o.uid, o.title, o.start, o.end, o.calendar) for o in events))
        if state == getattr(self, "_state", None):
            return
        self._state = state
        self.date, self.events, self.in_month, self.today = date, events, in_month, today
        self.set_class(not in_month, "outside")
        self.set_class(selected, "selected")
        self.set_class(today, "today")
        self.set_class(date.weekday() >= 5, "weekend")
        self.refresh()

    def on_click(self, event) -> None:
        app: CalvimApp = self.app  # type: ignore[assignment]
        if self.date is None or app.screen is not app.screen_stack[0]:
            return
        if event.chain >= 2:
            # Double-click adds an event, but only if the first click selected
            # this same day (it may have switched month under the pointer).
            if self.date == app.selected:
                app.add_event()
            return
        app.count = app.pending = ""
        app.focus_list = False
        app.message = ""
        app.move_to(self.date)

    def render(self) -> Text:
        app: CalvimApp = self.app  # type: ignore[assignment]
        if self.date is None:
            return Text("")
        width = max(1, self.size.width)
        height = max(1, self.size.height)
        p = app.palette
        out = Text(no_wrap=True, overflow="crop")
        number = f" {self.date.day} " if self.today else f"{self.date.day}"
        if self.today:
            out.append(number, style=f"bold {p['background']} on {p['accent']}")
        else:
            holiday = any(o.calendar == holidays_src.PUBLIC_ID for o in self.events)
            if not self.in_month:
                out.append(number, style=p["dark_foreground"])
            else:
                out.append(number, style=f"bold {app.calendar_color(holidays_src.PUBLIC_ID)}" if holiday else "bold")
        room = height - 1
        shown = self.events if len(self.events) <= room else self.events[: max(0, room - 1)]
        for occ in shown:
            color = app.calendar_color(occ.calendar)
            label = "" if occ.all_day else format_time(occ.start_dt()) + " " if occ.start_dt().date() == self.date else ""
            out.append("\n")
            out.append("▎", style=color)
            dim = not self.in_month or occ.calendar == holidays_src.SCHOOL_ID
            out.append(clip(label + occ.title, width - 1), style=p["dark_foreground"] if dim else "")
        hidden = len(self.events) - len(shown)
        if hidden > 0:
            out.append("\n")
            out.append(clip(f"+{hidden} more", width), style=p["dark_foreground"])
        return out


class TextLine(Static):
    """A line of text that repaints only itself when it changes. Static.update
    asks for a full layout pass, which repaints every day cell too."""

    _text: Text | None = None

    def show(self, text: Text) -> None:
        if self._text is not None and text.plain == self._text.plain and text.spans == self._text.spans:
            return
        resized = self._text is None or text.cell_len != self._text.cell_len
        self._text = text
        self.refresh(layout=resized and self.styles.width is not None and self.styles.width.is_auto)

    def render(self) -> Text:
        return self._text or Text("")


class MonthArrow(Static):
    """‹ and › beside the month name: click to go back or forward a month."""

    def __init__(self, glyph: str, step: int, **kwargs) -> None:
        super().__init__(glyph, classes="arrow", **kwargs)
        self.step = step

    def on_click(self, event) -> None:
        app: CalvimApp = self.app  # type: ignore[assignment]
        if app.screen is app.screen_stack[0]:
            app.count = app.pending = ""
            app.focus_list = False
            app.shift_month(self.step)


class Agenda(Static):
    rows: list[tuple[int, int, int]] = []  # (first line, last line, event index) as drawn

    def on_click(self, event) -> None:
        app: CalvimApp = self.app  # type: ignore[assignment]
        if app.screen is not app.screen_stack[0]:
            return
        offset = event.get_content_offset(self)
        if offset is None:
            return
        app.count = app.pending = app.message = ""
        for first, last, index in self.rows:
            if first <= offset.y <= last:
                app.focus_list = True
                app.list_index = index
                app.redraw()
                if event.chain >= 2:
                    app.edit_selected()
                return
        if event.chain >= 2 and not self.rows:
            app.add_event()  # double-click an empty day's panel to add

    def render(self) -> Text:
        app: CalvimApp = self.app  # type: ignore[assignment]
        p = app.palette
        day = app.selected
        width = max(10, self.size.width)
        out = Text(no_wrap=True, overflow="crop")
        out.append(day.strftime("%A"), style=f"bold {p['accent']}")
        out.append("\n")
        out.append(day.strftime("%-d %B %Y"), style=p["dark_foreground"])
        out.append("\n\n")
        events = app.day_events(day)
        self.rows = []
        if not events:
            out.append("No events", style=p["dark_foreground"])
            out.append("\n\n")
            out.append("a", style=f"bold {p['accent']}")
            out.append(" to add one", style=p["dark_foreground"])
            return out
        for i, occ in enumerate(events):
            first_line = out.plain.count("\n")
            selected = app.focus_list and i == app.list_index
            color = app.calendar_color(occ.calendar)
            line_style = f"on {p['selection']}" if selected else ""
            marker = "▶ " if selected else "  "
            head = Text(no_wrap=True, overflow="ellipsis")
            head.append(marker, style=f"bold {p['accent']}")
            head.append("● ", style=color)
            head.append(time_label(occ, day), style=f"bold {p['cyan']}")
            if occ.recurring:
                head.append(" ↻", style=p["dark_foreground"])
            if occ.reminder is not None:
                head.append(f" · {format_duration(occ.reminder)}", style=p["dark_foreground"])
            head.stylize(line_style)
            out.append_text(head)
            out.append("\n")
            title = Text("    " + clip(occ.title, width - 4), style=f"bold {line_style}".strip())
            out.append_text(title)
            out.append("\n")
            for extra in (occ.location, app.calendar_name(occ.calendar)):
                if extra:
                    out.append("    " + clip(extra, width - 4) + "\n", style=f"{p['dark_foreground']} {line_style}".strip())
            self.rows.append((first_line, out.plain.count("\n") - 1, i))
            out.append("\n")
        return out


# -------------------------------------------------------------- dialogs
class VimInput(Input):
    """A text field where typing k then j quickly acts as Escape, like `inoremap kj <Esc>`."""

    KJ_TIMEOUT = 0.5

    class Escape(Message):
        def __init__(self, field: "VimInput") -> None:
            super().__init__()
            self.field = field

    _last_k = 0.0

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("select_on_focus", False)  # i/a place the cursor; don't select all
        super().__init__(*args, **kwargs)

    async def _on_key(self, event) -> None:
        pos = self.cursor_position
        if (event.character == "j" and time.monotonic() - self._last_k < self.KJ_TIMEOUT
                and self.selection.is_empty and pos > 0 and self.value[pos - 1] == "k"):
            event.stop()
            event.prevent_default()
            self.value = self.value[: pos - 1] + self.value[pos:]
            self.cursor_position = pos - 1
            self._last_k = 0.0
            self.post_message(self.Escape(self))
            return
        self._last_k = time.monotonic() if event.character == "k" else 0.0
        await super()._on_key(event)


class VimSelect(Select):
    """A Select whose open menu moves with j/k as well as the arrows, and that
    tells the form when the menu closes."""

    BINDINGS = [Binding("j", "menu_down", show=False), Binding("k", "menu_up", show=False)]

    class Closed(Message):
        pass

    def action_menu_down(self) -> None:
        if self.expanded:
            self.query_one(SelectOverlay).action_cursor_down()

    def action_menu_up(self) -> None:
        if self.expanded:
            self.query_one(SelectOverlay).action_cursor_up()

    def _watch_expanded(self, expanded: bool) -> None:
        super()._watch_expanded(expanded)
        if not expanded:
            self.post_message(self.Closed())


class FormBody(Vertical, can_focus=True):
    """Holds focus in normal mode, so keys reach the form rather than a field."""


class EventForm(ModalScreen[dict | None]):
    """Add or edit an event. mode: new, event (a one-off), series (all of a
    repeating event: its date stays put), or one (one occurrence of it)."""

    BINDINGS = [("ctrl+s", "save", "Save")]
    FIELD_IDS = ("title", "date", "start", "end", "all_day", "remind_on", "remind", "repeat", "until",
                 "location", "notes", "calendar")

    def __init__(self, *, title: str, date: dt.date, start: dt.time, end: dt.time, all_day: bool,
                 location: str, notes: str, calendars: list[CalendarInfo], calendar_id: str,
                 heading: str, mode: str = "new", repeat: str = "none", until: dt.date | None = None,
                 remind_on: bool = True, remind_text: str = "10m") -> None:
        super().__init__()
        self.values = dict(title=title, date=date, start=start, end=end, all_day=all_day,
                           location=location, notes=notes)
        self.calendars, self.calendar_id = calendars, calendar_id
        self.heading, self.mode = heading, mode
        self.repeat, self.until = repeat, until
        self.remind_on, self.remind_text = remind_on, remind_text

    def compose(self) -> ComposeResult:
        v = self.values
        with FormBody(id="form"):
            yield Label(self.heading, id="form-title")
            if self.mode == "series":
                yield Label("Changes apply to every occurrence.", classes="hint")
            elif self.mode == "one":
                yield Label("Only this occurrence changes.", classes="hint")
            yield Label("Title", classes="field")
            yield VimInput(v["title"], id="title", placeholder="What's happening?")
            with Horizontal(classes="row"):
                with Vertical(classes="col"):
                    yield Label("Date" if self.mode != "series" else "Date (series start stays)", classes="field")
                    yield VimInput(v["date"].isoformat(), id="date", placeholder="today, fri, 24/12",
                                   disabled=self.mode == "series")
                with Vertical(classes="col"):
                    yield Label("Start", classes="field")
                    yield VimInput(format_time(v["start"]), id="start", placeholder="9am", disabled=v["all_day"])
                with Vertical(classes="col"):
                    yield Label("End", classes="field")
                    yield VimInput(format_time(v["end"]), id="end", placeholder="10:30", disabled=v["all_day"])
            with Horizontal(classes="row", id="flags"):
                yield Checkbox("All day", v["all_day"], id="all_day")
                yield Checkbox("Remind me", self.remind_on, id="remind_on", disabled=v["all_day"])
                yield VimInput(self.remind_text, id="remind", placeholder="10m, 2h",
                               disabled=v["all_day"] or not self.remind_on)
                yield Label("before", id="remind-label")
            if self.mode != "one":
                options = [(label, key) for key, (label, _) in REPEATS.items()]
                if self.repeat == CUSTOM_REPEAT:
                    options.append(("Custom rule (kept as is)", CUSTOM_REPEAT))
                with Horizontal(classes="row"):
                    with Vertical(classes="col wide"):
                        yield Label("Repeat", classes="field")
                        yield VimSelect(options, value=self.repeat, allow_blank=False, id="repeat",
                                        type_to_search=False)
                    with Vertical(classes="col"):
                        yield Label("Until", classes="field")
                        yield VimInput(self.until.isoformat() if self.until else "", id="until",
                                       placeholder="forever", disabled=self.repeat in ("none", CUSTOM_REPEAT))
            yield Label("Location", classes="field")
            yield VimInput(v["location"], id="location")
            yield Label("Notes", classes="field")
            yield VimInput(v["notes"], id="notes")
            if len(self.calendars) > 1:
                yield Label("Calendar", classes="field")
                yield VimSelect([(c.name, c.id) for c in self.calendars], value=self.calendar_id,
                                allow_blank=False, id="calendar", type_to_search=False)
            yield Label("", id="error")
            yield Static(id="mode", classes="hint")

    # ------------------------------------------------- vim-style navigation
    # Normal mode: j/k pick a field, i/a edit it, Enter saves, Esc cancels.
    # Insert mode: typing goes into the field; Esc or kj returns to normal.
    current = 0
    _pending = ""

    def fields(self) -> list:
        out = []
        for name in self.FIELD_IDS:
            found = self.query(f"#{name}")
            if found and not found.first().disabled:
                out.append(found.first())
        return out

    def on_mount(self) -> None:
        if self.mode == "new":
            self.edit_field(0, at_end=True)  # a new event starts typing its title
        else:
            self.to_normal()

    def mark_current(self) -> None:
        fields = self.fields()
        self.current = max(0, min(self.current, len(fields) - 1))
        for i, field in enumerate(fields):
            field.set_class(i == self.current, "current")
        for name in self.FIELD_IDS:
            found = self.query(f"#{name}")
            if found and found.first().disabled:
                found.first().remove_class("current")
        insert = isinstance(self.focused, Input)
        mode = self.query_one("#mode", Static)
        if insert:
            mode.update("[b]-- INSERT --[/b]   Esc or kj done · Enter save")
        else:
            mode.update("[b]NORMAL[/b]   j k field · i a edit · cc change · Space toggle · Enter save · Esc cancel")
        self.query_one("#form").set_class(insert, "inserting")

    def to_normal(self) -> None:
        self.query_one("#form", FormBody).focus()
        self.call_after_refresh(self.mark_current)

    def edit_field(self, index: int | None = None, *, at_end: bool = False, clear: bool = False) -> None:
        fields = self.fields()
        if index is not None:
            self.current = index
        field = fields[self.current]
        if isinstance(field, Input):
            if clear:
                field.value = ""
            field.focus()
            field.cursor_position = len(field.value) if at_end else 0
        elif isinstance(field, Checkbox):
            field.toggle()
        elif isinstance(field, Select):
            field.focus()
            field.action_show_overlay()
        self.call_after_refresh(self.mark_current)

    def on_descendant_focus(self, event) -> None:
        # Clicking a field (or Tab) enters it, so keep `current` in step with focus.
        fields = self.fields()
        if self.focused in fields:
            self.current = fields.index(self.focused)
        self.call_after_refresh(self.mark_current)

    def on_vim_select_closed(self, event: VimSelect.Closed) -> None:
        self.to_normal()

    def on_key(self, event) -> None:
        if isinstance(self.focused, Input):
            if event.key == "escape":
                event.stop()
                event.prevent_default()
                self.to_normal()
            return
        if not isinstance(self.focused, FormBody):
            return  # an open menu handles its own keys
        event.stop()
        event.prevent_default()
        key, char = event.key, event.character or ""
        count = len(self.fields())
        if self._pending:
            sequence, self._pending = self._pending + char, ""
            if sequence == "gg":
                self.current = 0
            elif sequence == "cc":
                self.edit_field(clear=True)
                return
            self.mark_current()
            return
        if char in ("j",) or key in ("down", "tab"):
            self.current = min(count - 1, self.current + 1)
        elif char in ("k",) or key in ("up", "shift+tab"):
            self.current = max(0, self.current - 1)
        elif char == "G":
            self.current = count - 1
        elif char in ("g", "c"):
            self._pending = char
        elif char in ("i", "I"):
            self.edit_field()
        elif char in ("a", "A"):
            self.edit_field(at_end=True)
        elif char == "S":
            self.edit_field(clear=True)
        elif char == " " or key == "space" or char == "x":
            field = self.fields()[self.current]
            if isinstance(field, (Checkbox, Select)):
                self.edit_field()
                return
        elif char == "D":
            field = self.fields()[self.current]
            if isinstance(field, Input):
                field.value = ""
        elif key == "enter":
            self.action_save()
            return
        elif key == "escape":
            self.action_cancel()
            return
        self.mark_current()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        all_day = self.query_one("#all_day", Checkbox).value
        remind_on = self.query_one("#remind_on", Checkbox)
        if event.checkbox.id == "all_day":
            for field in ("#start", "#end"):
                self.query_one(field, Input).disabled = all_day
            remind_on.disabled = all_day  # reminders are for timed events
        self.query_one("#remind", Input).disabled = all_day or not remind_on.value
        fields = self.fields()
        self.current = fields.index(event.checkbox) if event.checkbox in fields else self.current
        self.call_after_refresh(self.mark_current)

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "repeat":
            self.query_one("#until", Input).disabled = event.value in ("none", CUSTOM_REPEAT)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.action_save()

    def on_vim_input_escape(self, event: VimInput.Escape) -> None:
        event.stop()
        self.to_normal()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        error = self.query_one("#error", Label)
        get = lambda name: self.query_one(f"#{name}", Input).value
        title = get("title").strip()
        if not title:
            error.update("A title is needed.")
            return
        repeat, until, reminder = None, None, None
        try:
            date = self.values["date"] if self.mode == "series" else parse_date(get("date"))
            all_day = self.query_one("#all_day", Checkbox).value
            start_t = end_t = None
            if not all_day:
                start_t = parse_time(get("start"))
                end_t = parse_time(get("end")) if get("end").strip() else None
                if self.query_one("#remind_on", Checkbox).value:
                    reminder = parse_duration(get("remind"))
            if self.mode != "one":
                repeat = str(self.query_one("#repeat", Select).value)
                if repeat not in ("none", CUSTOM_REPEAT) and get("until").strip():
                    until = parse_date(get("until"), date)
        except ValueError as err:
            error.update(str(err).capitalize() + ".")
            return
        if until is not None and until < date:
            error.update("The repeat ends before the event starts.")
            return
        if all_day:
            start, end = date, date + dt.timedelta(days=1)
        else:
            start = dt.datetime.combine(date, start_t, LOCAL_TZ)
            end = dt.datetime.combine(date, end_t, LOCAL_TZ) if end_t else start + dt.timedelta(hours=1)
            if end <= start:
                end += dt.timedelta(days=1)  # 22:00–01:00 runs past midnight
        calendar_id = self.calendar_id
        if len(self.calendars) > 1:
            calendar_id = str(self.query_one("#calendar", Select).value)
        self.dismiss(dict(title=title, start=start, end=end, location=get("location").strip(),
                          notes=get("notes").strip(), calendar=calendar_id, repeat=repeat, until=until,
                          reminder=reminder))


class Confirm(ModalScreen[str | None]):
    """A one-key question: returns the key pressed from `choices`, or None."""

    def __init__(self, question: str, choices: dict[str, str]) -> None:
        super().__init__()
        self.question, self.choices = question, choices

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm"):
            yield Label(self.question, id="question")
            yield Label("   ".join(f"[b]{k}[/b] {v}" for k, v in self.choices.items()) + "   [b]Esc[/b] cancel",
                        classes="hint")

    def on_key(self, event) -> None:
        event.stop()
        if event.key == "escape":
            self.dismiss(None)
        elif event.character in self.choices:
            self.dismiss(event.character)


HELP = """\
[b]Move[/b]
  h j k l / arrows   day / week          H L   previous / next month
  0  $               start / end of week gg G  first / last day of month
  t                  today               3j    counts work on any move
  31 Enter  31G      the 31st of this month
  15feb Enter        a date: 15 feb, 15feb25, 15/2/25, 3-11-2031
[b]Events[/b]
  a  o               add on the selected day
  Enter  Tab  i      into the day's events (j k to choose)
  e  Enter           edit the chosen event (repeating: this one or all)
  dd                 delete the chosen event
  Esc  Tab           back to the month
[b]Event form[/b]
  j k  gg G          choose a field      i  a        edit it (start / end of text)
  cc  S  D           change / clear      Space       toggle All day, open a menu
  Esc  kj            stop editing        Enter       save; Esc (not editing) cancels
[b]More[/b]
  /text  n  N        search forward, next, previous
  :today :q          commands; :2027-01-15 or :fri jumps to a date
  :holidays AU-VIC   holiday region (auto from time zone; off hides)
  :school off        hide school holidays (on shows them)
  q                  quit                ?     this help
"""


class HelpScreen(ModalScreen[None]):
    def compose(self) -> ComposeResult:
        with Vertical(id="help"):
            yield Label("calvim", id="help-title")
            yield Static(HELP)
            yield Label("Press any key to close", classes="hint")

    def on_key(self, event) -> None:
        event.stop()
        self.dismiss(None)


# ------------------------------------------------------------------- app
class CalvimApp(App):
    CSS_PATH = "calvim.tcss"
    TITLE = "calvim"
    ENABLE_COMMAND_PALETTE = False
    # Keys go to the app itself; only the : and / line takes focus, and only while open.
    AUTO_FOCUS = None

    def __init__(self) -> None:
        super().__init__()
        self.store = Store()
        self.config = load_config()
        self.holidays = self.make_holidays()
        self.palette = load_palette()
        self._theme_mtime = colors_mtime()
        self._theme_generation = 0
        self.selected = dt.date.today()
        self.focus_list = False
        self.list_index = 0
        self.count = ""
        self.pending = ""
        self.search = ""
        self.message = ""
        self._cache_range: tuple[dt.date, dt.date] | None = None
        self._cache: list[Occurrence] = []
        self._calendars: dict[str, CalendarInfo] = {}
        self._command_mode = ":"

    # ---------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield MonthArrow("‹", -1, id="prev-month")
            yield TextLine(id="month-title")
            yield MonthArrow("›", 1, id="next-month")
        with Horizontal(id="body"):
            with Vertical(id="month"):
                with Grid(id="weekdays"):
                    for name in WEEKDAY_NAMES:
                        yield Label(name, classes="weekday")
                with Grid(id="days"):
                    for _ in range(42):
                        yield DayCell()
            yield Agenda(id="agenda")
        yield TextLine(id="status")
        yield VimInput(id="command")

    def on_mount(self) -> None:
        self.apply_theme()
        command = self.query_one("#command", Input)
        command.display = False
        command.can_focus = False
        self.set_focus(None)
        self.set_interval(2, self.check_theme)
        self.reload()

    # ----------------------------------------------------------- theme
    def apply_theme(self) -> None:
        self._theme_generation += 1
        name = f"omarchy-{self._theme_generation}"
        self.register_theme(textual_theme(self.palette, name))
        self.theme = name

    def check_theme(self) -> None:
        mtime = colors_mtime()
        if mtime != self._theme_mtime:
            self._theme_mtime = mtime
            self.palette = load_palette()
            self.apply_theme()
            self.redraw()

    # -------------------------------------------------------- holidays
    def holiday_region(self) -> str | None:
        """The configured region, 'off', or the one the time zone suggests."""
        wanted = str(self.config.get("holidays", "auto"))
        if wanted.lower() == "off":
            return None
        if wanted.lower() == "auto":
            return holidays_src.detect_region()
        return wanted

    def make_holidays(self) -> holidays_src.Holidays:
        school = str(self.config.get("school_holidays", "on")).lower() != "off"
        return holidays_src.Holidays(self.holiday_region(), school)

    def holidays_command(self, arg: str) -> None:
        arg = arg.strip()
        if not holidays_src.available():
            self.say("Holidays need the holidays library: see the README")
            return
        if not arg:
            region = self.holidays.region
            detected = holidays_src.detect_region()
            if region:
                how = "from your time zone" if str(self.config.get("holidays", "auto")) == "auto" else "set by you"
                self.say(f"Holidays for {region} ({how}) · :holidays AU-VIC to change · :holidays off")
            else:
                self.say(f"Holidays are off · :holidays {detected or 'AU-NSW'} to turn them on"
                         + (" · :holidays auto" if detected else ""))
            return
        if arg.lower() in ("off", "auto"):
            self.config["holidays"] = arg.lower()
        else:
            region = arg.upper().replace("_", " ")
            problem = holidays_src.check_region(region)
            if problem:
                self.say(f"Can't use {arg}: {problem}")
                return
            self.config["holidays"] = region
        save_config(self.config)
        self.holidays = self.make_holidays()
        self.reload()
        self.say(f"Holidays for {self.holidays.region}" if self.holidays.enabled else "Holidays off")

    def school_command(self, arg: str) -> None:
        on = arg.strip().lower() not in ("off", "no", "0")
        self.config["school_holidays"] = "on" if on else "off"
        save_config(self.config)
        self.holidays = self.make_holidays()
        self.reload()
        if on and self.holidays.enabled and not self.holidays.has_school:
            self.say(f"No school holiday data for {self.holidays.region}")
        else:
            self.say("School holidays " + ("on" if on else "off"))

    def calendar_color(self, calendar_id: str) -> str:
        if calendar_id == holidays_src.PUBLIC_ID:
            return self.palette["yellow"]
        if calendar_id == holidays_src.SCHOOL_ID:
            return self.palette["muted"] if "muted" in self.palette else self.palette["dark_foreground"]
        info = self._calendars.get(calendar_id)
        if info and info.color:
            return info.color
        ids = sorted(c for c in self._calendars if c not in holidays_src.IDS)
        index = ids.index(calendar_id) if calendar_id in ids else 0
        return self.palette[CALENDAR_HUES[index % len(CALENDAR_HUES)]]

    def calendar_name(self, calendar_id: str) -> str:
        own = [c for c in self._calendars if c not in holidays_src.IDS]
        if calendar_id not in holidays_src.IDS and len(own) <= 1:
            return ""
        info = self._calendars.get(calendar_id)
        return info.name if info else calendar_id

    # ------------------------------------------------------------ data
    def grid_start(self) -> dt.date:
        first = self.selected.replace(day=1)
        return first - dt.timedelta(days=first.weekday())

    def reload(self) -> None:
        self._calendars = {c.id: c for c in self.store.calendars() + self.holidays.calendars()}
        self._cache_range = None
        self.redraw()

    def events_between(self, first: dt.date, last: dt.date) -> list[Occurrence]:
        if self._cache_range is None or not (self._cache_range[0] <= first and last <= self._cache_range[1]):
            # A margin either side, so moving a month doesn't re-read every file.
            lo, hi = first - dt.timedelta(days=45), last + dt.timedelta(days=45)
            self._cache = self.all_occurrences(lo, hi)
            self._cache_range = (lo, hi)
        return [o for o in self._cache
                if o.covers(first) or o.covers(last) or (first <= (o.start if o.all_day else o.start_dt().date()) <= last)]

    def all_occurrences(self, first: dt.date, last: dt.date) -> list[Occurrence]:
        """Your events plus holidays: holidays first, then all-day, then by time."""
        out = self.store.occurrences(first, last) + self.holidays.occurrences(first, last)
        rank = {holidays_src.PUBLIC_ID: 0, holidays_src.SCHOOL_ID: 2}
        out.sort(key=lambda o: (rank.get(o.calendar, 1), not o.all_day, o.start_dt(), o.title.lower()))
        return out

    def day_events(self, day: dt.date) -> list[Occurrence]:
        return [o for o in self.events_between(day, day) if o.covers(day)]

    # ---------------------------------------------------------- drawing
    def redraw(self) -> None:
        start = self.grid_start()
        today = dt.date.today()
        days = [start + dt.timedelta(days=i) for i in range(42)]
        events = self.events_between(days[0], days[-1])
        for cell, day in zip(self.query(DayCell), days):
            cell.show(day, [o for o in events if o.covers(day)], in_month=day.month == self.selected.month,
                      today=day == today, selected=day == self.selected)
        p = self.palette
        title = Text()
        title.append(self.selected.strftime("%B "), style=f"bold {p['accent']}")
        title.append(self.selected.strftime("%Y"), style=f"bold {p['foreground']}")
        self.query_one("#month-title", TextLine).show(title)
        count = len(self.day_events(self.selected))
        if self.list_index >= count:
            self.list_index = max(0, count - 1)
        if self.focus_list and count == 0:
            self.focus_list = False
        self.query_one("#agenda", Agenda).refresh()
        self.query_one("#agenda").set_class(self.focus_list, "focused")
        self.update_status()

    def update_status(self) -> None:
        p = self.palette
        status = Text(no_wrap=True, overflow="ellipsis")
        mode = "EVENTS" if self.focus_list else "MONTH"
        status.append(f" {mode} ", style=f"bold {p['background']} on {p['accent']}")
        status.append(" ")
        if self.count or self.pending:
            status.append(self.count + self.pending, style=f"bold {p['yellow']}")
            status.append(" ")
        if self.count and not self.count.isdigit():
            status.append("Enter jump · Esc cancel", style=p["dark_foreground"])
        elif self.message:
            status.append(self.message)
        elif self.focus_list:
            status.append("j/k choose · e edit · dd delete · a add · Esc back", style=p["dark_foreground"])
        else:
            status.append("hjkl move · H/L month · a add · Enter events · / search · ? help",
                          style=p["dark_foreground"])
        self.query_one("#status", TextLine).show(status)

    def say(self, message: str) -> None:
        self.message = message
        self.update_status()

    # ------------------------------------------------------------ moves
    def move_to(self, day: dt.date) -> None:
        self.selected = day
        self.list_index = 0
        self.redraw()

    # Letters that move when typed after a number (15j, 3l, 31G, 20gg); any other
    # letter, or a space / . -, turns the number into a date: 15 feb, 15/2/25.
    COUNT_MOTIONS = set("hjklwbHLGg")
    _j_undo: tuple | None = None

    def typing_date_key(self, key: str, char: str) -> bool:
        """Handle a key while a date is being typed (or about to be). True if used."""
        buf = self.count
        undo, self._j_undo = self._j_undo, None
        if undo and char in ("a", "u") and time.monotonic() - undo[0] < 0.6:
            _, digits, self.selected, self.list_index, self.focus_list = undo
            self.count = digits + "j" + char
            self.redraw()
            return True
        if not buf or self.pending:
            return False
        if buf.isdigit():
            if key == "backspace":
                self.count = buf[:-1]
                return True
            if key == "escape":
                self.count = ""
                return True
            if char and (char in " /.-," or (char.isalpha() and char not in self.COUNT_MOTIONS)):
                self.count += char
                return True
            return False
        # Typing a date: everything goes into it until Enter or Esc.
        if key == "enter":
            self.count = ""
            self.jump_to_text(buf)
        elif key == "escape":
            self.count = ""
        elif key == "backspace":
            self.count = buf[:-1]
        elif char and char.isprintable():
            self.count += char
        return True

    def jump_to_text(self, text: str) -> None:
        if text.strip().isdigit():
            self.jump_to_day(int(text.strip()))
            return
        try:
            day = parse_date(text, self.selected)
        except ValueError:
            self.say(f"Not a date: {text.strip()}")
            return
        self.focus_list = False
        self.move_to(day)

    def jump_to_day(self, day: int) -> None:
        last = calendar.monthrange(self.selected.year, self.selected.month)[1]
        self.focus_list = False
        if not 1 <= day <= last:
            self.say(f"{self.selected.strftime('%B')} has {last} days")
            return
        self.move_to(self.selected.replace(day=day))

    def shift_month(self, months: int) -> None:
        index = self.selected.year * 12 + self.selected.month - 1 + months
        year, month = divmod(index, 12)
        last = calendar.monthrange(year, month + 1)[1]
        self.move_to(dt.date(year, month + 1, min(self.selected.day, last)))

    # ------------------------------------------------------------- keys
    def on_key(self, event) -> None:
        if self.screen is not self.screen_stack[0]:
            return
        command = self.query_one("#command", Input)
        if command.display:
            if event.key == "escape":
                self.close_command()
                event.stop()
                event.prevent_default()
            return
        key, char = event.key, event.character or ""
        event.stop()
        event.prevent_default()
        self.message = ""

        if self.typing_date_key(key, char):
            self.update_status()
            return
        if char.isdigit() and not self.pending and (self.count or char != "0"):
            self.count += char
            self.update_status()
            return
        if self.count and char == "j" and not self.pending:
            # 15j moves 15 weeks, but 15jan is a date: remember how to undo the move.
            self._j_undo = (time.monotonic(), self.count, self.selected, self.list_index, self.focus_list)
        counted = bool(self.count)
        n = int(self.count or 1)
        self.count = ""

        if self.pending:
            sequence, self.pending = self.pending + char, ""
            if sequence == "gg" and counted:
                self.jump_to_day(n)
            elif sequence == "gg":
                if self.focus_list:
                    self.list_index = 0
                    self.redraw()
                else:
                    self.move_to(self.selected.replace(day=1))
            elif sequence == "dd" and self.focus_list:
                self.delete_selected()
            else:
                self.update_status()
            return

        # A number then Enter (or G, as in vim's 31G) jumps to that day of the month.
        if counted and (key == "enter" or char == "G"):
            self.jump_to_day(n)
            return
        if char in ("g", "d"):
            self.count = str(n) if counted and char == "g" else ""  # keep it for 31gg
            self.pending = char
            self.update_status()
            return
        if char == ":" or char == "/":
            self.open_command(char)
            return
        if char == "?":
            self.push_screen(HelpScreen())
            return
        if char == "q" or key == "ctrl+c":
            self.exit()
            return
        if char in ("a", "o"):
            self.add_event()
            return
        if char == "n" and self.search:
            self.find(self.search, forward=True)
            return
        if char == "N" and self.search:
            self.find(self.search, forward=False)
            return
        if key == "ctrl+l":
            self.reload()
            return

        if self.focus_list:
            self.list_key(key, char, n)
        else:
            self.grid_key(key, char, n)

    def grid_key(self, key: str, char: str, n: int) -> None:
        day = dt.timedelta(days=1)
        moves = {"h": -day, "left": -day, "l": day, "right": day,
                 "k": -7 * day, "up": -7 * day, "j": 7 * day, "down": 7 * day,
                 "b": -7 * day, "w": 7 * day}
        name = char if char in moves else key
        if name in moves:
            self.move_to(self.selected + moves[name] * n)
        elif char == "H" or key == "ctrl+u" or key == "pageup":
            self.shift_month(-n)
        elif char == "L" or key == "ctrl+d" or key == "pagedown":
            self.shift_month(n)
        elif char in ("0", "^"):
            self.move_to(self.selected - dt.timedelta(days=self.selected.weekday()))
        elif char == "$":
            self.move_to(self.selected + dt.timedelta(days=6 - self.selected.weekday()))
        elif char == "G":
            last = calendar.monthrange(self.selected.year, self.selected.month)[1]
            self.move_to(self.selected.replace(day=last))
        elif char == "t":
            self.move_to(dt.date.today())
        elif key in ("enter", "tab") or char in ("i", "e"):
            if self.day_events(self.selected):
                self.focus_list = True
                self.list_index = 0
                self.redraw()
                if char == "e" and len(self.day_events(self.selected)) == 1:
                    self.edit_selected()
            else:
                self.say("No events on this day · a to add one")
        else:
            self.update_status()

    def list_key(self, key: str, char: str, n: int) -> None:
        count = len(self.day_events(self.selected))
        if char == "j" or key == "down":
            self.list_index = min(count - 1, self.list_index + n)
        elif char == "k" or key == "up":
            self.list_index = max(0, self.list_index - n)
        elif char == "G":
            self.list_index = count - 1
        elif key in ("enter",) or char == "e":
            self.edit_selected()
            return
        elif key in ("escape", "tab", "shift+tab") or char == "h":
            self.focus_list = False
        self.redraw()

    # --------------------------------------------------------- commands
    def open_command(self, mode: str) -> None:
        self._command_mode = mode
        command = self.query_one("#command", Input)
        command.value = ""
        command.placeholder = "search events…" if mode == "/" else "today · q · 15 feb · 2027-01-15 · fri"
        command.border_title = mode
        command.display = True
        command.can_focus = True
        self.query_one("#status").display = False
        command.focus()

    def close_command(self) -> None:
        command = self.query_one("#command", Input)
        command.display = False
        command.can_focus = False
        self.query_one("#status").display = True
        self.set_focus(None)

    def on_vim_input_escape(self, event: VimInput.Escape) -> None:
        if event.field.id == "command":
            self.close_command()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "command":
            return
        text = event.value.strip()
        self.close_command()
        if self._command_mode == "/":
            if text:
                self.search = text
                self.find(text, forward=True)
            return
        self.run_command(text)

    def run_command(self, text: str) -> None:
        if not text:
            return
        cmd = text.lower()
        if cmd in ("q", "q!", "quit", "wq", "x"):
            self.exit()
        elif cmd in ("today", "t"):
            self.move_to(dt.date.today())
        elif cmd in ("help", "h"):
            self.push_screen(HelpScreen())
        elif cmd.split()[0] in ("holidays", "hol"):
            self.holidays_command(text.split(None, 1)[1] if " " in text else "")
        elif cmd.split()[0] == "school":
            self.school_command(text.split(None, 1)[1] if " " in text else "on")
        elif cmd in ("reload", "e", "e!"):
            self.reload()
            self.say("Reloaded")
        else:
            try:
                self.move_to(parse_date(text, self.selected))
            except ValueError:
                self.say(f"Not a command or date: {text}")

    def find(self, query: str, forward: bool) -> None:
        q = query.lower()
        lo, hi = self.selected - dt.timedelta(days=730), self.selected + dt.timedelta(days=730)
        matches = [o for o in self.all_occurrences(lo, hi)
                   if q in f"{o.title} {o.location} {o.notes}".lower()]

        def day_of(o: Occurrence) -> dt.date:
            return o.start if o.all_day else o.start_dt().date()  # type: ignore[return-value]

        if forward:
            hits = sorted((m for m in matches if day_of(m) > self.selected), key=lambda o: o.start_dt())
        else:
            hits = sorted((m for m in matches if day_of(m) < self.selected), key=lambda o: o.start_dt(), reverse=True)
        if not hits:
            self.say(f"No {'later' if forward else 'earlier'} events matching “{query}”")
            return
        hit = hits[0]
        self.move_to(day_of(hit))
        events = self.day_events(self.selected)
        for i, occ in enumerate(events):
            if occ.uid == hit.uid:
                self.list_index = i
        self.focus_list = True
        self.redraw()
        self.say(f"/{query}")

    # ------------------------------------------------------------ edits
    def default_calendar(self) -> str:
        wanted = self.config.get("default_calendar")
        if wanted in self._calendars:
            return wanted
        remote = [c.id for c in self.store.calendars() if c.remote]
        return remote[0] if remote else LOCAL_CALENDAR

    def add_event(self) -> None:
        now = dt.datetime.now(LOCAL_TZ)
        if self.selected == now.date():
            start = (now + dt.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0).time()
        else:
            start = dt.time(9, 0)
        end = (dt.datetime.combine(self.selected, start) + dt.timedelta(hours=1)).time()
        form = EventForm(title="", date=self.selected, start=start, end=end, all_day=False, location="",
                         notes="", calendars=self.store.calendars(), calendar_id=self.default_calendar(),
                         heading="New event", remind_text=format_duration(default_reminder()))
        self.push_screen(form, self.save_new)

    def save_new(self, result: dict | None) -> None:
        if not result:
            return
        self.store.add(result["calendar"], result["title"], result["start"], result["end"],
                       result["location"], result["notes"], result["repeat"] or "none", result["until"],
                       result["reminder"])
        if result["calendar"] != self.config.get("default_calendar"):
            self.config["default_calendar"] = result["calendar"]
            save_config(self.config)
        self.focus_list = False
        self.reload()
        start = result["start"]
        self.move_to(start if isinstance(start, dt.date) and not isinstance(start, dt.datetime) else start.date())
        self.say(f"Added “{result['title']}”")

    def selected_event(self) -> Occurrence | None:
        events = self.day_events(self.selected)
        if not events:
            return None
        return events[min(self.list_index, len(events) - 1)]

    def edit_selected(self) -> None:
        occ = self.selected_event()
        if occ is None:
            return
        if occ.calendar in holidays_src.IDS:
            self.say("Holidays are built in · :holidays off or :school off hides them")
            return
        if not occ.recurring:
            self.open_edit(occ, "event")
            return
        question = f"Edit repeating event “{clip(occ.title, 40)}”?"
        self.push_screen(Confirm(question, {"o": "only this one", "a": "all"}),
                         lambda answer: answer and self.open_edit(occ, "one" if answer == "o" else "series"))

    def open_edit(self, occ: Occurrence, mode: str) -> None:
        start, end = occ.start_dt(), occ.end_dt()
        repeat, until = self.store.repeat_of(occ) if mode != "one" else ("none", None)
        calendars = [self._calendars[occ.calendar]] if occ.calendar in self._calendars else self.store.calendars()
        heading = {"one": "Edit this occurrence", "series": "Edit repeating event"}.get(mode, "Edit event")
        form = EventForm(title=occ.title, date=occ.start if occ.all_day else start.date(),
                         start=start.time() if not occ.all_day else dt.time(9),
                         end=end.time() if not occ.all_day else dt.time(10), all_day=occ.all_day,
                         location=occ.location, notes=occ.notes, calendars=calendars,
                         calendar_id=occ.calendar, heading=heading, mode=mode, repeat=repeat, until=until,
                         remind_on=occ.reminder is not None or occ.all_day,
                         remind_text=format_duration(occ.reminder if occ.reminder is not None else default_reminder()))

        def done(result: dict | None) -> None:
            if not result:
                return
            try:
                if mode == "one":
                    self.store.update_one(occ, result["title"], result["start"], result["end"],
                                          result["location"], result["notes"], reminder=result["reminder"])
                else:
                    self.store.update(occ, result["title"], result["start"], result["end"],
                                      result["location"], result["notes"], result["repeat"], result["until"],
                                      reminder=result["reminder"])
            except Exception as err:  # the file changed or vanished under us
                self.say(f"Couldn't save: {err}")
                return
            self.focus_list = False  # back to the month, not the day's list
            self.reload()
            self.say(f"Saved “{result['title']}”")

        self.push_screen(form, done)

    def delete_selected(self) -> None:
        occ = self.selected_event()
        if occ is None:
            return
        if occ.calendar in holidays_src.IDS:
            self.say("Holidays are built in · :holidays off or :school off hides them")
            return
        if occ.recurring:
            question, choices = f"Delete repeating event “{clip(occ.title, 40)}”?", {"o": "only this one", "a": "all"}
        else:
            question, choices = f"Delete “{clip(occ.title, 40)}”?", {"y": "delete"}

        def done(answer: str | None) -> None:
            if not answer:
                return
            try:
                self.store.delete(occ, whole_series=answer != "o")
            except Exception as err:
                self.say(f"Couldn't delete: {err}")
                return
            self.reload()
            self.say(f"Deleted “{occ.title}”")

        self.push_screen(Confirm(question, choices), done)



def run() -> None:
    CalvimApp().run()
