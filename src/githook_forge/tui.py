"""Minimal curses TUI: units list (toggle, install) and a log tail.

Keys: up/down select, space toggle, i install, l logs, q quit.
"""
import curses

from . import installer
from .execlog import read_log
from .registry import Registry


def _line(win, y: int, text: str, attr: int = 0) -> None:
    height, width = win.getmaxyx()
    if 0 <= y < height:
        win.addstr(y, 0, text[: width - 1], attr)


def _draw_units(win, units: list, selected: int, status: str) -> None:
    win.erase()
    _line(win, 0, "githook_forge units  [space]=toggle  [i]=install  [l]=logs  [q]=quit", curses.A_BOLD)
    if not units:
        _line(win, 2, "no units installed")
    height = win.getmaxyx()[0]
    first = max(0, selected - (height - 5))
    for row, u in enumerate(units[first:first + max(0, height - 4)]):
        i = first + row
        attr = curses.A_REVERSE if i == selected else curses.A_NORMAL
        color = curses.color_pair(1 if u["state"] == "enabled" else 2)
        marker = ">" if i == selected else " "
        _line(win, 2 + row, f"{marker} {u['name']:<20} {u['version']:<8} {u['state']:<8} "
                            f"prio={u['priority']:<4} {','.join(u['hooks'])}", attr | color)
    _line(win, height - 1, status)
    win.refresh()


def _draw_logs(win) -> None:
    win.erase()
    _line(win, 0, "execution log  [l]=back  [q]=quit", curses.A_BOLD)
    height = win.getmaxyx()[0]
    for i, e in enumerate(read_log(limit=200)[-max(1, height - 2):]):
        who = e.get("unit") or e.get("path", "-")
        _line(win, 1 + i, f"{e.get('ts','?')} {e.get('event','?'):<14} hook={e.get('hook','-'):<18} "
                          f"{who:<16} exit={e.get('exit','-')}")
    win.refresh()


def _ask(win, prompt: str) -> str:
    # The answer gets its own lines below the prompt, so long paths wrap.
    top = max(0, win.getmaxyx()[0] - 6)
    win.move(top, 0)
    win.clrtobot()
    _line(win, top, prompt)
    win.move(top + 1, 0)
    curses.echo()
    curses.curs_set(1)
    try:
        return win.getstr(400).decode("utf-8", "replace").strip()
    finally:
        curses.noecho()
        curses.curs_set(0)


def _install(win) -> str:
    source = _ask(win, "install from (github:owner/repo[@ref], pypi:name or path): ")
    if not source:
        return ""
    try:
        try:
            record = installer.install(source)
        except installer.TrustRequired as e:
            win.erase()
            _line(win, 0, f"{e.name} runs its own code on your machine.", curses.A_BOLD)
            for i, finding in enumerate(e.findings[: win.getmaxyx()[0] - 4]):
                _line(win, 2 + i, "  " + finding)
            if _ask(win, "Have you reviewed it, and trust it? [y/N] ").lower() != "y":
                return "not installed"
            record = installer.install(source, trust=True)
    except Exception as e:  # keep the screen usable; show what went wrong
        return f"error: {e}"
    return f"installed {record['name']} {record['version']} ({record['state']})"


def run_tui() -> int:
    reg = Registry()

    def main(win):
        curses.curs_set(0)
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)
        curses.init_pair(2, curses.COLOR_RED, -1)
        selected, pane, status = 0, "units", ""
        while True:
            units = reg.all()
            selected = max(0, min(selected, len(units) - 1))
            if pane == "units":
                _draw_units(win, units, selected, status)
            else:
                _draw_logs(win)
            ch = win.getch()
            if ch == ord("q"):
                return 0
            if ch == ord("l"):
                pane = "logs" if pane == "units" else "units"
            elif pane == "units":
                status = ""
                if ch == curses.KEY_UP:
                    selected -= 1
                elif ch == curses.KEY_DOWN:
                    selected += 1
                elif ch == ord("i"):
                    status = _install(win)
                elif ch == ord(" ") and units:
                    unit = units[selected]
                    try:
                        if unit["state"] == "enabled":
                            reg.set_state(unit["name"], "disabled")
                        else:
                            installer.enable(unit["name"])
                    except installer.InstallError as e:
                        status = str(e)

    return curses.wrapper(main)
