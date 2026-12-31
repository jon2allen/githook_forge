"""Chained dispatch for one git hook type.

Order: the repository's own hook, then the hooks folder that was active before
the forge, then enabled units sorted by (priority, name).

  - pre-commit, pre-merge-commit: units get the NUL-delimited staged paths on stdin
  - commit-msg: argv[1] is the message file
  - pre-push: git's ref lines are buffered and replayed to every script
  - exit 0 continues; anything else aborts, unless the unit set continue_on_error
  - GITHOOK_FORGE_CHAIN guards against recursive self-dispatch
"""
import difflib
import os
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import legacy as legacy_stage
from . import sandbox
from .execlog import log_event, redact
from .gitutil import git, nul_split, rev_parse
from .manifest import DEFAULT_MAX_INPUT, KNOWN_HOOKS, STAGED_HOOKS
from .registry import Registry, RegistryError
from .transform import Transform
from .trust import tree_digest

LOCAL_GUARDS = {"pre-commit": "GIT_LOCAL_HOOK_RAN",
                "pre-merge-commit": "GIT_LOCAL_HOOK_RAN",
                "commit-msg": "GIT_LOCAL_COMMIT_MSG_RAN"}
_SCISSORS = "------------------------ >8 ------------------------"


def _say(message: str) -> None:
    print(f"[githook-forge] {message}", file=sys.stderr, flush=True)


def _debug(message: str) -> None:
    """Generic trace line, shown when debug is on (config debug on | GITHOOK_FORGE_DEBUG=1)."""
    if Registry().debug():
        print(f"[githook-forge] debug: {message}", file=sys.stderr, flush=True)


# --- diff-debug: show what a unit changed ---

_DIFF_INLINE_CAP = 10


def _changed_lines(before: str, after: str) -> tuple[list, int]:
    """Changed lines only, as display strings, plus the total changed-line count."""
    a, b = before.splitlines(), after.splitlines()
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    out, total = [], 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        total += max(i2 - i1, j2 - j1)   # a replaced line counts once, not twice
        for k in range(i1, i2):
            out.append(f"L{k + 1} - {a[k]}")
        for k in range(j1, j2):
            out.append(f"      + {b[k]}")
    return out, total


def _report_diff(unit: str, hook: str, label: str, before: bytes, after: bytes) -> None:
    """With diff-debug on: log the full unified diff, print changed lines inline."""
    if not Registry().diff_debug() or before == after:
        return
    b_text, a_text = _decode_text(before), _decode_text(after)
    if b_text is None or a_text is None:
        log_event({"event": "diff", "unit": unit, "hook": hook, "path": label,
                   "binary": True, "before_bytes": len(before), "after_bytes": len(after)})
        print(f"[githook-forge] diff: {unit} {hook} {label}: binary changed "
              f"({len(before)} -> {len(after)} bytes)", file=sys.stderr, flush=True)
        return
    unified = "".join(difflib.unified_diff(
        b_text.splitlines(keepends=True), a_text.splitlines(keepends=True),
        fromfile=f"a/{label}", tofile=f"b/{label}"))
    log_event({"event": "diff", "unit": unit, "hook": hook, "path": label, "diff": unified})
    lines, total = _changed_lines(b_text, a_text)
    print(f"[githook-forge] diff: {unit} {hook} {label}: {total} line(s) changed",
          file=sys.stderr, flush=True)
    for line in lines[:_DIFF_INLINE_CAP]:
        print(f"  {line}", file=sys.stderr, flush=True)
    if len(lines) > _DIFF_INLINE_CAP:
        print(f"  ... and {len(lines) - _DIFF_INLINE_CAP} more (full diff in 'githook-forge log')",
              file=sys.stderr, flush=True)


# --- staged files ---

def _staged() -> list:
    return nul_split(git("diff", "--cached", "--name-only", "-z", "--diff-filter=d").stdout)


def _dirty() -> set:
    """Paths whose working copy differs from the index."""
    return set(nul_split(git("diff", "--name-only", "-z").stdout))


def _partial_commit() -> bool:
    """`git commit <path>` uses a temporary index; staging there corrupts the real one."""
    return Path(os.environ.get("GIT_INDEX_FILE", "index")).name.startswith("next-index-")


def _encode(paths: list) -> bytes:
    return b"".join(p.encode("utf-8", "surrogateescape") + b"\0" for p in paths)


def _stage(paths: list) -> None:
    git("update-index", "--add", "-z", "--stdin", input=_encode(paths))


def _snapshot(path: str):
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return ("other",)
    with open(path, "rb") as fh:
        return ("file", fh.read(), stat.S_IMODE(st.st_mode))


def _restore(path: str, snapshot) -> None:
    if snapshot is None:
        Path(path).unlink(missing_ok=True)
    elif snapshot[0] == "file":
        Path(path).write_bytes(snapshot[1])
        os.chmod(path, snapshot[2])


@contextmanager
def _at_top(needed: bool):
    """Staged paths are relative to the top of the work tree."""
    previous = os.getcwd()
    top = rev_parse("--show-toplevel") if needed else None
    if top:
        os.chdir(top)
    try:
        yield
    finally:
        os.chdir(previous)


def _index_tree() -> str:
    return git("write-tree", check=False).stdout.decode().strip()


# --- text-transform profile ---

def _exempt(name: str, paths: list) -> set:
    """Paths marked `-<unit name>` in .gitattributes."""
    if not paths:
        return set()
    out = git("check-attr", "-z", "--stdin", name, input=_encode(paths)).stdout
    fields = out.split(b"\0")
    return {fields[i].decode("utf-8", "surrogateescape")
            for i in range(0, len(fields) - 2, 3) if fields[i + 2] == b"unset"}


def _regular_staged() -> set:
    out = git("ls-files", "-s", "-z").stdout
    return {line.split("\t", 1)[1] for line in nul_split(out) if line.startswith("100")}


def _decode_text(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _transform_files(record: dict, hook: str) -> int:
    name, spec = record["name"], record["transform"]
    engine = Transform(spec)
    limit = spec.get("max_input_bytes", DEFAULT_MAX_INPUT)
    paths = _staged()
    skip = _exempt(name, paths)
    regular = _regular_staged()
    dirty, partial = _dirty(), _partial_commit()
    blocked, fixes = [], []
    for path in paths:
        if path in skip or path not in regular:
            continue
        data = git("cat-file", "blob", f":0:{path}").stdout
        if len(data) > limit:
            _say(f"{name}: skipped {path!r}, larger than max_input_bytes")
            continue
        text = _decode_text(data)
        if text is None or engine.apply(text) == text:
            continue
        if not record["mutating"]:
            blocked.append((path, "it needs changes"))
        elif path in dirty:
            blocked.append((path, "it has unstaged edits"))
        elif partial:
            blocked.append((path, "this is a 'git commit <path>' commit"))
        else:
            working = _decode_text(Path(path).read_bytes())
            if working is None:
                blocked.append((path, "its working copy is not UTF-8 text"))
            else:
                fixes.append((path, working, engine.apply(working)))
    # Change nothing unless every file that needs a fix can be fixed safely.
    if not blocked and fixes:
        for path, before, text in fixes:
            _report_diff(name, hook, path, before.encode("utf-8"), text.encode("utf-8"))
            Path(path).write_bytes(text.encode("utf-8"))
        _stage([path for path, _, _ in fixes])
        for path, _, _ in fixes:
            staged = _decode_text(git("cat-file", "blob", f":0:{path}").stdout)
            if staged is None or engine.apply(staged) != staged:
                blocked.append((path, "it could not be fixed automatically"))
            else:
                _say(f"{name}: cleaned {path!r}")
    for path, reason in blocked:
        _say(f"{name}: rejected {path!r}: {reason}. Exempt it in .gitattributes with: <path> -{name}")
    return 1 if blocked else 0


def _transform_message(record: dict, args: list) -> int:
    name, spec = record["name"], record["transform"]
    if not args:
        _say(f"{name}: no commit message file")
        return 2
    path = Path(args[0])
    if path.is_symlink() or not path.is_file():
        _say(f"{name}: the commit message must be a regular file")
        return 2
    text = _decode_text(path.read_bytes())
    if text is None:
        _say(f"{name}: the commit message must be UTF-8 text")
        return 1
    # Leave the diff below git's scissors line (commit -v) alone.
    cut = text.find(_SCISSORS)
    if cut >= 0:
        cut = text.rfind("\n", 0, cut) + 1
    head, tail = (text[:cut], text[cut:]) if cut >= 0 else (text, "")
    if len(head.encode("utf-8")) > spec.get("max_input_bytes", DEFAULT_MAX_INPUT):
        _say(f"{name}: commit message is larger than max_input_bytes")
        return 1
    cleaned = Transform(spec).apply(head)
    if cleaned == head:
        return 0
    if not record["mutating"]:
        _say(f"{name}: rejected: the commit message needs changes")
        return 1
    new_text = (cleaned + tail).encode("utf-8")
    _report_diff(name, "commit-msg", str(path), text.encode("utf-8"), new_text)
    path.write_bytes(new_text)
    _say(f"{name}: cleaned the commit message")
    return 0


# --- exec profile ---

def _run_exec(record: dict, unit_dir: Path, hook: str, args: list,
              stdin_data: bytes | None, env: dict) -> int:
    name = record["name"]
    entry = unit_dir / record["entry"]
    cmd = [sys.executable, str(entry)] if record["entry"].endswith(".py") else [str(entry)]
    env = sandbox.scrub(env, record.get("sandbox", False))
    env.update(GITHOOK_FORGE_UNIT=name, PYTHONDONTWRITEBYTECODE="1")    # keep the pinned tree unchanged
    if record.get("sandbox"):
        writable = [rev_parse("--show-toplevel"), rev_parse("--git-common-dir"), rev_parse("--git-dir")]
        cmd = sandbox.wrap(cmd + args, writable)
    else:
        cmd = cmd + args
    rc, timed_out = sandbox.run(cmd, stdin_data, env, record.get("timeout") or 300)
    if timed_out:
        _say(f"unit {name} timed out")
        log_event({"event": "unit_timeout", "hook": hook, "unit": name})
    return rc


def _run_restaging(record: dict, unit_dir: Path, hook: str, stdin_data: bytes, env: dict) -> int:
    """Run a mutating unit on staged files and stage only what is safe to stage."""
    paths = _staged()
    before = {p: _snapshot(p) for p in paths}
    dirty, partial = _dirty(), _partial_commit()
    rc = _run_exec(record, unit_dir, hook, [], stdin_data, env)
    changed = [p for p in paths if _snapshot(p) != before[p]]
    for path in changed:
        old = before[path]
        old_bytes = old[1] if old and old[0] == "file" else b""
        new_bytes = Path(path).read_bytes() if os.path.lexists(path) else b""
        _report_diff(record["name"], hook, path, old_bytes, new_bytes)
    unsafe = [p for p in changed if partial or p in dirty]
    for path in unsafe:
        _restore(path, before[path])
        reason = "this is a 'git commit <path>' commit" if partial else "it has unstaged edits"
        _say(f"{record['name']}: cannot fix {path!r} because {reason}; your copy was left as it was")
    if unsafe:
        return rc or 1
    if rc == 0:
        # a file the unit deleted is left staged as it was
        kept = [p for p in changed if os.path.lexists(p)]
        if kept:
            _stage(kept)
    return rc


def run_unit(record: dict, unit_dir: Path, hook: str, args: list,
             stdin_data: bytes | None, env: dict) -> int:
    """Run one unit, either profile. Raises OSError/CalledProcessError on failure to run."""
    if record.get("profile") == "text-transform":
        if hook == "commit-msg":
            return _transform_message(record, args)
        return _transform_files(record, hook)
    if hook in STAGED_HOOKS:
        stdin_data = _encode(_staged())
        if record["mutating"]:
            return _run_restaging(record, unit_dir, hook, stdin_data, env)
        return _run_exec(record, unit_dir, hook, [], stdin_data, env)
    if hook == "commit-msg" and args:
        msg = Path(args[0])
        before = msg.read_bytes() if msg.is_file() and not msg.is_symlink() else None
        rc = _run_exec(record, unit_dir, hook, args, stdin_data, env)
        if before is not None and msg.is_file():
            _report_diff(record["name"], hook, str(msg), before, msg.read_bytes())
        return rc
    return _run_exec(record, unit_dir, hook, args, stdin_data, env)


# --- chain ---

def _run_script(path: Path, hook: str, args: list, stdin_data: bytes | None, env: dict, stage: str) -> int:
    start = time.monotonic()
    _debug(f"{stage} hook {path.name}: start {hook}")
    try:
        proc = subprocess.run([str(path), *args], input=stdin_data, env=env)
        rc = proc.returncode
    except OSError as e:
        _say(f"cannot run {path}: {e}")
        rc = 2
    _debug(f"{stage} hook {path.name}: finish {hook} (exit {rc}, "
           f"{round((time.monotonic() - start) * 1000, 1)}ms)")
    log_event({"event": "script", "hook": hook, "stage": stage, "path": str(path), "exit": rc,
               "duration_ms": round((time.monotonic() - start) * 1000, 1)})
    if rc != 0:
        _say(f"{stage} hook {path} blocked {hook} (exit {rc}).")
    return rc if rc >= 0 else 1


def dispatch(hook: str, args: list, registry: Registry | None = None,
             stdin_data: bytes | None = None) -> int:
    """Run the whole chain for `hook`. Returns the exit code git should see."""
    if hook not in KNOWN_HOOKS:
        _say(f"unknown hook type: {hook}")
        return 2
    # Loop guard: a script that re-invokes the dispatcher for the same hook exits 0.
    # The marker is passed to children only, never set in our own environment.
    if os.environ.get("GITHOOK_FORGE_CHAIN") == hook:
        return 0
    if hook == "pre-push" and stdin_data is None:
        stdin_data = b"" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.buffer.read()

    reg = registry or Registry()
    try:
        records = reg.all()
    except RegistryError as e:
        log_event({"event": "registry_error", "hook": hook, "error": str(e)})
        if reg.fail_closed():
            _say(f"{e}; fail-closed: aborting.")
            return 2
        _say(f"{e}; fail-open: units are skipped.")
        records = []

    env = dict(os.environ, GITHOOK_FORGE_CHAIN=hook, GITHOOK_FORGE_HOOK=hook)
    guard = LOCAL_GUARDS.get(hook)
    run_local = not (guard and os.environ.get(guard))
    if guard:
        env[guard] = "1"    # the forge runs the repo-local hook once, for everyone

    _debug(f"dispatch {hook} args={redact(args)}")
    log_event({"event": "dispatch", "hook": hook, "args": redact(args)})

    # Stages 1 and 2: the repository's hook, then the previous hooks folder.
    folder = legacy_stage.backup_dir()
    scripts = []
    local = legacy_stage.local_hook(hook, folder) if run_local else None
    if local:
        scripts.append(("local", local))
    # A unit still waiting for review does not replace anything yet.
    installed = {r["name"] for r in records if r.get("trusted", True)}
    scripts += [("legacy", p) for p in legacy_stage.legacy_hooks(folder, hook, installed)]
    for stage, path in scripts:
        rc = _run_script(path, hook, args, stdin_data, env, stage)
        if rc != 0:
            return rc

    # Stage 3: units.
    units = [r for r in records
             if r["state"] == "enabled" and hook in r["hooks"]
             and hook not in r.get("disabled_hooks", [])]
    with _at_top(hook in STAGED_HOOKS and bool(units)):
        tree = _index_tree() if hook == "pre-merge-commit" and units else None
        rc = _run_units(reg, units, hook, args, stdin_data, env)
        if rc == 0 and tree is not None and _index_tree() != tree:
            _say("files were fixed and staged, but git leaves such changes out of an automatic "
                 "merge commit. Run 'git commit' to finish the merge.")
            return 1
    return rc


def _run_units(reg: Registry, units: list, hook: str, args: list,
               stdin_data: bytes | None, env: dict) -> int:
    for record in units:
        name = record["name"]
        unit_dir = reg.unit_dir(name)
        start = time.monotonic()
        started = False
        try:
            if tree_digest(unit_dir) != record["sha256"]:
                _say(f"unit {name} changed since it was installed (sha256 differs); not running it. "
                     "Reinstall it after checking the files.")
                log_event({"event": "drift", "hook": hook, "unit": name})
                rc = 2
            else:
                _debug(f"unit {name}: start {hook}")
                started = True
                rc = run_unit(record, unit_dir, hook, list(args), stdin_data, env)
        except (OSError, subprocess.CalledProcessError, KeyError, ValueError) as e:
            rc = 2
            _say(f"unit {name} could not run: {e}")
            log_event({"event": "unit_error", "hook": hook, "unit": name, "error": str(e), "exit": rc})
        elapsed_ms = round((time.monotonic() - start) * 1000, 1)
        if started:
            _debug(f"unit {name}: finish {hook} (exit {rc}, {elapsed_ms}ms)")
        log_event({"event": "unit", "hook": hook, "unit": name, "exit": rc,
                   "duration_ms": elapsed_ms,
                   "mutating": record["mutating"]})
        if rc == 0:
            continue
        if record["continue_on_error"]:
            _say(f"unit {name} failed (exit {rc}); continue_on_error=true, continuing.")
            continue
        _say(f"unit {name} blocked {hook} (exit {rc}).")
        return rc if rc in (1, 2) else 1
    return 0
