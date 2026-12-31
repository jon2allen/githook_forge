"""Append-only JSONL execution log."""
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .paths import log_file

_TS = "%Y-%m-%dT%H:%M:%SZ"


def redact(args: list) -> list:
    """Drop credentials embedded in URLs (pre-push passes the remote URL)."""
    return [re.sub(r"(?<=://)[^/\s]*@", "***@", a) for a in args]


def log_event(event: dict, file: Path | None = None) -> None:
    """Never let logging problems change the outcome of a git operation."""
    try:
        f = file or log_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        event = {"ts": time.strftime(_TS, time.gmtime()), **event}
        with f.open("a", encoding="utf-8", errors="backslashreplace") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"[githook-forge] cannot write log: {e}", file=sys.stderr)


def parse_since(text: str) -> str:
    """'30m' / '2h' / '7d' ago, or an ISO date/time (UTC unless it says otherwise)."""
    m = re.fullmatch(r"(\d+)([mhd])", text)
    if m:
        unit = {"m": "minutes", "h": "hours", "d": "days"}[m.group(2)]
        when = datetime.now(timezone.utc) - timedelta(**{unit: int(m.group(1))})
    else:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).strftime(_TS)


def read_log(file: Path | None = None, limit: int | None = None,
             hook: str | None = None, unit: str | None = None,
             since: str | None = None) -> list:
    f = file or log_file()
    if not f.is_file():
        return []
    events = []
    for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue    # a torn or damaged line must not hide the rest
        if isinstance(event, dict):
            events.append(event)
    if hook:
        events = [e for e in events if e.get("hook") == hook]
    if unit:
        events = [e for e in events if e.get("unit") == unit]
    if since:
        start = parse_since(since)
        events = [e for e in events if e.get("ts", "") >= start]
    if limit is not None:
        events = [] if limit <= 0 else events[-limit:]
    return events
