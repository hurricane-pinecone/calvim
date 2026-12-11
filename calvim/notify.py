"""Desktop notifications shortly before events start.

``calvim notify`` checks once and sends a notification for each reminder
that has come due. Reminders belong to events (an alarm in the event's .ics
file, set with "Remind me" in the form); new timed events get one 10 minutes
before unless ``default_reminder`` in config.toml says otherwise. ``calvim notifications on`` installs a background timer that
runs that check every minute, whether or not calvim is open: a systemd user
timer on Linux, a launchd agent on macOS.

This module deliberately avoids importing Textual, so the minute-by-minute
check stays quick.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from .config import load_config
from .parse import describe_duration
from .store import LOCAL_TZ, Occurrence, Store

DEFAULT_REMINDER = dt.timedelta(minutes=10)
LOOKAHEAD = dt.timedelta(days=8)  # reminders can be up to 7 days before
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "calvim"
SENT_FILE = STATE_DIR / "notified.json"
GRACE = dt.timedelta(seconds=90)  # still tell you if the laptop woke just after the start

UNIT = "calvim-notify"
SYSTEMD_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user"
LAUNCHD_LABEL = "io.github.hurricane-pinecone.calvim.notify"
LAUNCHD_PLIST = Path.home() / "Library/LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def default_reminder() -> dt.timedelta:
    """What the form fills in for new events."""
    from .parse import parse_duration
    try:
        return parse_duration(str(load_config().get("default_reminder", "10m")))
    except ValueError:
        return DEFAULT_REMINDER


# ------------------------------------------------------------------ checking
def due(now: dt.datetime, store: Store | None = None) -> list[tuple[Occurrence, dt.timedelta]]:
    """(event, reminder) pairs whose reminder time has come and whose event
    hasn't started more than a moment ago. Missed reminders (the computer was
    asleep) still go out, as long as the event is yet to start."""
    store = store or Store()
    out = []
    for occ in store.occurrences(now.date(), (now + LOOKAHEAD).date()):
        if occ.all_day:
            continue
        until_start = occ.start_dt() - now
        if until_start <= -GRACE:
            continue
        for reminder in occ.reminders:
            if until_start <= reminder + dt.timedelta(seconds=30):
                out.append((occ, reminder))
    return out


def _key(occ: Occurrence, reminder: dt.timedelta) -> str:
    return f"{occ.uid}|{occ.start_dt().isoformat()}|{int(reminder.total_seconds())}"


def _load_sent() -> dict[str, str]:
    try:
        return json.loads(SENT_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save_sent(sent: dict[str, str], now: dt.datetime) -> None:
    cutoff = (now - dt.timedelta(days=2)).isoformat()
    sent = {k: v for k, v in sent.items() if v >= cutoff}
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SENT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sent))
    tmp.replace(SENT_FILE)


def message(occ: Occurrence, now: dt.datetime) -> tuple[str, str]:
    start, end = occ.start_dt(), occ.end_dt()
    left = start - now
    when = "Starting now" if left.total_seconds() < 30 else f"In {describe_duration(left)}"
    span = start.strftime("%H:%M") + (f"–{end.strftime('%H:%M')}" if end > start else "")
    body = f"{when} · {span}"
    if occ.location:
        body += f"\n{occ.location}"
    return occ.title, body


def send(title: str, body: str) -> bool:
    if platform.system() == "Darwin":
        # Pass the text as arguments, never spliced into the script.
        script = ["-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                  "-e", "end run"]
        cmd = ["osascript", *script, title, body]
    elif shutil.which("notify-send"):
        # Most Linux notification servers read the body as markup: escape it so
        # event text shows exactly as typed.
        cmd = ["notify-send", "--app-name=calvim", "--icon=x-office-calendar", "--urgency=normal",
               title, html.escape(body, quote=False)]
    else:
        print(f"{title}: {body}", file=sys.stderr)
        return False
    try:
        return subprocess.run(cmd, check=False, timeout=10, capture_output=True).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check(now: dt.datetime | None = None) -> int:
    """Send any notifications that are due. Returns how many were sent."""
    now = now or dt.datetime.now(LOCAL_TZ)
    sent = _load_sent()
    count = 0
    told = set()
    for occ, reminder in due(now):
        key = _key(occ, reminder)
        if key in sent:
            continue
        sent[key] = now.isoformat()  # don't retry every minute if sending fails
        if (occ.uid, occ.start_dt()) in told:
            continue  # two overdue reminders for one event (after sleep): one notification
        told.add((occ.uid, occ.start_dt()))
        if send(*message(occ, now)):
            count += 1
    _save_sent(sent, now)
    return count


# ---------------------------------------------------------------- installing
def _command() -> list[str]:
    """How the background job should run calvim."""
    found = shutil.which("calvim")
    if found:
        return [str(Path(found).absolute())]
    return [sys.executable, "-m", "calvim"]


def _pythonpath() -> str:
    return str(Path(__file__).resolve().parent.parent)


def install() -> str:
    cmd = _command() + ["notify"]
    if platform.system() == "Darwin":
        LAUNCHD_PLIST.parent.mkdir(parents=True, exist_ok=True)
        args = "".join(f"\n        <string>{html.escape(a)}</string>" for a in cmd)
        LAUNCHD_PLIST.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>{LAUNCHD_LABEL}</string>
    <key>ProgramArguments</key>
    <array>{args}
    </array>
    <key>EnvironmentVariables</key>
    <dict><key>PYTHONPATH</key><string>{html.escape(_pythonpath())}</string></dict>
    <key>StartInterval</key><integer>60</integer>
    <key>RunAtLoad</key><true/>
</dict>
</plist>
""")
        subprocess.run(["launchctl", "unload", str(LAUNCHD_PLIST)], capture_output=True)
        subprocess.run(["launchctl", "load", "-w", str(LAUNCHD_PLIST)], check=True)
        return f"Notifications on: launchd agent {LAUNCHD_LABEL}"
    SYSTEMD_DIR.mkdir(parents=True, exist_ok=True)
    quoted = " ".join(f'"{a}"' if " " in a else a for a in cmd)
    (SYSTEMD_DIR / f"{UNIT}.service").write_text(f"""[Unit]
Description=calvim: notify about upcoming events

[Service]
Type=oneshot
Environment=PYTHONPATH={_pythonpath()}
ExecStart={quoted}
""")
    (SYSTEMD_DIR / f"{UNIT}.timer").write_text(f"""[Unit]
Description=calvim: check for upcoming events every minute

[Timer]
OnCalendar=*-*-* *:*:00
AccuracySec=1s

[Install]
WantedBy=timers.target
""")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", f"{UNIT}.timer"], check=True, capture_output=True)
    return f"Notifications on: events with a reminder will notify you (systemd timer {UNIT}.timer)"


def uninstall() -> str:
    if platform.system() == "Darwin":
        if LAUNCHD_PLIST.exists():
            subprocess.run(["launchctl", "unload", "-w", str(LAUNCHD_PLIST)], capture_output=True)
            LAUNCHD_PLIST.unlink()
        return "Notifications off"
    subprocess.run(["systemctl", "--user", "disable", "--now", f"{UNIT}.timer"], capture_output=True)
    for suffix in ("service", "timer"):
        (SYSTEMD_DIR / f"{UNIT}.{suffix}").unlink(missing_ok=True)
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    return "Notifications off"


def enabled() -> bool:
    if platform.system() == "Darwin":
        return LAUNCHD_PLIST.exists()
    result = subprocess.run(["systemctl", "--user", "is-active", f"{UNIT}.timer"], capture_output=True, text=True)
    return result.stdout.strip() == "active"


def main(args: list[str]) -> int:
    if not args:
        n = check()
        return 0 if n >= 0 else 1
    action = args[0]
    if action == "on":
        print(install())
    elif action == "off":
        print(uninstall())
    elif action == "status":
        state = "on" if enabled() else "off"
        print(f"Notifications {state}. New events remind you {describe_duration(default_reminder())} before"
              f" (change with default_reminder in ~/.config/calvim/config.toml)")
    else:
        print("usage: calvim notifications [on | off | status]")
        return 2
    return 0
