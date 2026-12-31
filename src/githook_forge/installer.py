"""Install, update and remove units, and manage the trampolines and
core.hooksPath that make git call the dispatcher."""
import os
import shlex
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import sources, trust as trust_mod
from .gitutil import config_get, config_set, config_unset
from .legacy import BACKUP_KEY
from .manifest import KNOWN_HOOKS, MANIFEST_NAME, load_and_validate
from .paths import githook_forge_home, hooks_dir
from .registry import Registry

MARKER = "# githook_forge dispatcher trampoline"

TRAMPOLINE = """#!/bin/sh
{marker} for {hook}
if [ -z "${{GITHOOK_FORGE_HOME:-}}" ]; then GITHOOK_FORGE_HOME={home}; export GITHOOK_FORGE_HOME; fi
if [ -z "${{GITHOOK_FORGE_DIR:-}}" ]; then GITHOOK_FORGE_DIR={folder}; export GITHOOK_FORGE_DIR; fi
PY={python}
RUN={run}
if [ ! -x "$PY" ] || [ ! -f "$RUN" ]; then
    echo "[githook-forge] cannot start ($PY $RUN); run 'githook-forge setup' again" >&2
    [ -e "$GITHOOK_FORGE_HOME/fail_closed" ] && exit 1
    exit 0
fi
exec "$PY" "$RUN" dispatch {hook} "$@"
"""


class InstallError(ValueError):
    pass


class TrustRequired(InstallError):
    def __init__(self, name: str, findings: list):
        super().__init__(f"unit {name!r} runs its own code; review it, then install with --trust")
        self.name = name
        self.findings = findings


def _is_ours(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    return MARKER in path.read_text(encoding="utf-8", errors="ignore")


def check_hooks_dir(target: Path | None = None) -> None:
    """Refuse to overwrite any hook the forge did not write."""
    folder = target or hooks_dir()
    foreign = [h for h in KNOWN_HOOKS
               if os.path.lexists(folder / h) and not _is_ours(folder / h)]
    if foreign:
        raise InstallError(f"{folder} holds hooks githook-forge did not write ({', '.join(foreign)}); "
                           "choose another GITHOOK_FORGE_DIR")


def write_trampolines(hooks: Path | None = None) -> list:
    """Write one dispatcher trampoline per known hook type. Returns paths written."""
    target = hooks or hooks_dir()
    check_hooks_dir(target)
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for hook in KNOWN_HOOKS:
        p = target / hook
        p.write_text(TRAMPOLINE.format(
            marker=MARKER, hook=hook, home=shlex.quote(str(githook_forge_home())),
            folder=shlex.quote(str(target)), python=shlex.quote(sys.executable),
            run=shlex.quote(str(Path(__file__).resolve().parent / "_run.py"))), encoding="utf-8")
        p.chmod(0o755)
        written.append(p)
    return written


def _same_path(value: str, target: Path) -> bool:
    return os.path.realpath(os.path.expanduser(value)) == os.path.realpath(target)


def ensure_hooks_path(hooks: Path | None = None) -> str | None:
    """Point global core.hooksPath at the forge. A previous value is saved under
    the forge's own key and its hooks stay in the chain. Returns it if replaced."""
    target = hooks or hooks_dir()
    previous = config_get("core.hooksPath")
    if previous and _same_path(previous, target):
        return None
    if previous:
        config_set(BACKUP_KEY, previous)
    else:
        config_unset(BACKUP_KEY)    # a leftover value would be chained by mistake
    config_set("core.hooksPath", str(target))
    return previous or None


def setup() -> str | None:
    write_trampolines()
    return ensure_hooks_path()


def restore() -> str | None:
    """Undo setup: give core.hooksPath its previous value, or unset it."""
    current = config_get("core.hooksPath")
    if not current or not _same_path(current, hooks_dir()):
        raise InstallError(f"core.hooksPath is {current or 'unset'!r}, not the forge's; nothing to restore")
    previous = config_get(BACKUP_KEY)
    if previous:
        config_set("core.hooksPath", previous)
    else:
        config_unset("core.hooksPath")
    config_unset(BACKUP_KEY)
    return previous or None


@contextmanager
def _staged(source: str, reg: Registry):
    """Fetch and validate into a temp folder. Yields (folder, unit, info)."""
    reg.units.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fetch-", dir=reg.units) as tmp:
        folder = Path(tmp) / "unit"
        info = sources.fetch(source, folder)
        if not (folder / MANIFEST_NAME).is_file():
            ref = f" at {info['ref']}" if info["ref"] else ""
            raise InstallError(f"{source}{ref} has no {MANIFEST_NAME}, so it is not a githook-forge unit")
        yield folder, load_and_validate(folder), info


def _check_signature(folder: Path, require: bool) -> str | None:
    status, signer = trust_mod.verify_signature(folder)
    if require and status != "trusted":
        raise InstallError(f"a trusted signature is required; this unit is {status}")
    return signer


def _place(folder: Path, dest: Path) -> None:
    old = dest.with_name(f".{dest.name}.old")
    shutil.rmtree(old, ignore_errors=True)
    if dest.exists():
        dest.rename(old)
    folder.rename(dest)
    shutil.rmtree(old, ignore_errors=True)


def install(source: str, registry: Registry | None = None, *, trust: bool = False,
            no_exec: bool = False, sandboxed: bool = False,
            require_signature: bool = False) -> dict:
    """Fetch, validate, copy into units/, register. Returns the registry record."""
    reg = registry or Registry()
    if sources.parse_source(source).kind == "local":
        source = str(sources.parse_source(source).path)
    check_hooks_dir()
    reg.load()    # fail before fetching if the registry is damaged
    with _staged(source, reg) as (folder, unit, info):
        signer = _check_signature(folder, require_signature)
        needs_trust = unit.profile == "exec"
        if needs_trust and not (trust or no_exec):
            raise TrustRequired(unit.name, trust_mod.scan(folder))
        digest = trust_mod.tree_digest(folder)
        existing = reg.get(unit.name)
        _place(folder, reg.unit_dir(unit.name))
    state = "disabled" if no_exec or (existing and existing["state"] == "disabled") else "enabled"
    record = reg.add(unit, source, digest, state=state, trusted=trust or not needs_trust,
                     sandbox=sandboxed, commit=info["commit"], ref=info["ref"], signer=signer)
    record["replaced"] = existing["source"] if existing else None
    record["previous_hooks_path"] = setup()
    return record


def enable(name: str, registry: Registry | None = None, *, trust: bool = False) -> bool:
    reg = registry or Registry()
    record = reg.get(name)
    if not record:
        return False
    if not record.get("trusted", True) and not trust:
        raise InstallError(f"{name} was installed without trust; review {reg.unit_dir(name)}, "
                           "then enable it with --trust")
    return reg.set_state(name, "enabled", trusted=True)


def update(name: str, registry: Registry | None = None, *, trust: bool = False,
           yes: bool = False) -> dict:
    """Look for a newer version. It is applied only with `trust` (exec units)
    or `yes`/`trust` (text-transform units)."""
    reg = registry or Registry()
    record = reg.get(name)
    if not record:
        raise InstallError(f"no such unit: {name}")
    source = sources.newer_source(record["source"])
    with _staged(source, reg) as (folder, unit, info):
        if unit.name != name:
            raise InstallError(f"the new version is named {unit.name!r}, not {name!r}")
        digest = trust_mod.tree_digest(folder)
        result = {"name": name, "old": record["version"], "new": unit.version,
                  "old_commit": record.get("commit"), "new_commit": info["commit"]}
        if digest == record["sha256"]:
            return dict(result, status="current")
        signer = _check_signature(folder, bool(record.get("signer")))
        if not (trust if unit.profile == "exec" else (trust or yes)):
            return dict(result, status="available", findings=trust_mod.scan(folder))
        _place(folder, reg.unit_dir(name))
    reg.add(unit, source, digest, state=record["state"], trusted=True,
            sandbox=record.get("sandbox", False), commit=info["commit"], ref=info["ref"], signer=signer)
    return dict(result, status="updated")


def uninstall(name: str, registry: Registry | None = None) -> bool:
    reg = registry or Registry()
    record = reg.get(name)
    if not record:
        return False
    reg.remove(name)
    dest = reg.unit_dir(name)
    if dest.exists():
        shutil.rmtree(dest)
    return True
