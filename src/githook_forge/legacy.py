"""The stages that run before units: the repository's own hook, then the hooks
folder that was active before the forge (core.hooksPath backup)."""
import os
import re
from pathlib import Path

from .gitutil import config_get, rev_parse
from .paths import hooks_dir

BACKUP_KEY = "githookforge.hooksPathBackup"
SIBLING_PROJECTS = ("emdash", "emoji")
_HEADER = re.compile(r"^# Portable Git (pre-commit|commit-msg) hook", re.M)
_DETECTOR = re.compile(r"^[ \t]*[^#\s].*detect_([A-Za-z0-9_-]+)\.py", re.M)
_FIX = re.compile(r"^[ \t]*[^#\s].*--fix", re.M)


def backup_dir() -> Path | None:
    value = config_get(BACKUP_KEY, path=True)
    if not value:
        return None
    path = Path(value).absolute()    # relative hooksPath is relative to the work tree
    return None if _same(path, hooks_dir()) else path


def _same(a: Path, b: Path) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def _runnable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def local_hook(hook: str, legacy: Path | None) -> Path | None:
    common = rev_parse("--git-common-dir")
    if common is None:
        return None
    folder = common / "hooks"
    if _same(folder, hooks_dir()) or (legacy and _same(folder, legacy)):
        return None
    path = folder / hook
    return path if _runnable(path) else None


def cleaner_name(path: Path) -> str | None:
    """Name of the standalone cleaner in this script ('emoji', 'emdash'), if any."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    found = _DETECTOR.search(text)
    if found and _HEADER.search(text) and _FIX.search(text):
        return found.group(1)
    return None


def _numbered(folder: Path, base: str) -> list:
    extra = sorted(p for p in folder.glob(base + ".[0-9]*") if not p.name.endswith(".disabled"))
    return [p for p in [folder / base, *extra] if _runnable(p)]


def legacy_hooks(folder: Path | None, hook: str, installed: set) -> list:
    """Scripts to run from the backed-up folder, in order.

    A standalone cleaner is left out only when a unit of the same name is
    installed. A left-out script can no longer call its siblings, so they are
    listed here instead, under the same rule."""
    if folder is None:
        return []
    active = folder / hook
    if not _runnable(active):
        return []
    if cleaner_name(active) not in installed:
        return [active]    # it runs its own siblings
    cleaners, others = [], []
    for project in SIBLING_PROJECTS:
        cleaners += _numbered(folder, f"{hook}-{project}")
    cleaners = [p for p in cleaners if cleaner_name(p) not in installed]
    # A cleaner that still runs calls <hook>-legacy itself.
    if not any(cleaner_name(p) for p in cleaners):
        others = [p for p in _numbered(folder, f"{hook}-legacy") if cleaner_name(p) not in installed]
    return cleaners + others
