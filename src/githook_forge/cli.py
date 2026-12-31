"""githook_forge command line interface."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__, conformance, installer, templates, trust
from .dispatcher import dispatch
from .execlog import log_event, read_log
from .gitutil import config_get
from .legacy import BACKUP_KEY
from .manifest import KNOWN_HOOKS, PROFILES, load_and_validate
from .paths import hooks_dir
from .registry import Registry, RegistryError


def _err(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def _print_table(rows, headers) -> None:
    widths = [len(h) for h in headers]
    for r in rows:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], len(str(c)))
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print(fmt.format(*["-" * w for w in widths]))
    for r in rows:
        print(fmt.format(*[str(c) for c in r]))


def _show_findings(findings: list) -> None:
    if findings:
        print("review aid (not a guarantee), these files mention risky calls:", file=sys.stderr)
        for line in findings:
            print(f"  {line}", file=sys.stderr)


def cmd_install(args) -> int:
    try:
        record = installer.install(args.source, trust=args.trust, no_exec=args.no_exec,
                                   sandboxed=args.sandbox, require_signature=args.require_signature)
    except installer.TrustRequired as e:
        _show_findings(e.findings)
        return _err(str(e))
    if record["replaced"] and record["replaced"] != record["source"]:
        print(f"replaced the {record['name']} unit installed from {record['replaced']}")
    print(f"installed {record['name']} {record['version']} (state={record['state']}, source={record['source']})")
    print(f"hooks: {', '.join(record['hooks'])}  priority: {record['priority']}")
    if record["signer"]:
        print(f"signed by {record['signer']}")
    if record["previous_hooks_path"]:
        print(f"core.hooksPath was {record['previous_hooks_path']}; its hooks stay in the chain. "
              "Undo with: githook-forge restore")
    return 0


def cmd_uninstall(args) -> int:
    if not installer.uninstall(args.name):
        return _err(f"no such unit: {args.name}")
    print(f"uninstalled {args.name}")
    if not Registry().all():
        print("no units left; 'githook-forge restore' gives core.hooksPath its previous value")
    return 0


def cmd_enable(args) -> int:
    if not installer.enable(args.name, trust=args.trust):
        return _err(f"no such unit: {args.name}")
    print(f"enabled {args.name}")
    return 0


def cmd_disable(args) -> int:
    if not Registry().set_state(args.name, "disabled"):
        return _err(f"no such unit: {args.name}")
    print(f"disabled {args.name}")
    return 0


def cmd_list(args) -> int:
    units = Registry().all()
    if args.json:
        print(json.dumps(units, indent=2))
        return 0
    if not units:
        print("no units installed (githook-forge install <path|github:owner/repo|pypi:name>)")
        return 0
    def hooks_cell(u):
        off = u.get("disabled_hooks", [])
        return ",".join(h + ("(off)" if h in off else "") for h in u["hooks"])

    _print_table(
        [[u["name"], u["version"], u["state"], u["priority"], u.get("profile", "exec"),
          "yes" if trust.allowlisted(u["sha256"]) else "no", hooks_cell(u),
          u["source"], u["sha256"][:12]] for u in units],
        ["name", "version", "state", "prio", "profile", "verified", "hooks", "source", "sha256"],
    )
    return 0


def cmd_update(args) -> int:
    result = installer.update(args.name, trust=args.trust, yes=args.yes)

    def label(version, commit):
        return f"{version} ({commit[:12]})" if commit else version

    change = f"{label(result['old'], result['old_commit'])} -> {label(result['new'], result['new_commit'])}"
    if result["status"] == "current":
        print(f"{args.name} is up to date ({label(result['old'], result['old_commit'])})")
    elif result["status"] == "updated":
        print(f"updated {args.name}: {change}")
    else:
        _show_findings(result["findings"])
        print(f"available for {args.name}: {change}\nrerun with --trust (or --yes for text-transform) to switch")
    return 0


def cmd_run(args) -> int:
    return dispatch(args.hook, args.args)


def cmd_log(args) -> int:
    for e in read_log(limit=args.last, hook=args.hook, unit=args.unit, since=args.since):
        if args.json:
            print(json.dumps(e, ensure_ascii=False))
        else:
            who = e.get("unit") or e.get("path", "-")
            took = f" {e['duration_ms']}ms" if "duration_ms" in e else ""
            print(f"{e.get('ts','?')}  {e.get('event','?'):<14} hook={e.get('hook','-'):<18} "
                  f"{who:<20} exit={e.get('exit','-')}{took}")
            if e.get("event") == "diff":
                print(f"  path: {e.get('path', '-')}")
                if e.get("binary"):
                    print(f"  binary changed: {e.get('before_bytes', '?')} -> "
                          f"{e.get('after_bytes', '?')} bytes")
                for line in e.get("diff", "").splitlines():
                    print(f"  {line}")
    return 0


def _mode(current: str) -> str:
    if not current:
        return "none (core.hooksPath is unset)"
    path = os.path.realpath(os.path.expanduser(current))
    if path == os.path.realpath(hooks_dir()):
        return "forge"
    if path == os.path.realpath(os.path.expanduser("~/.git_hooks")):
        return "solo (standalone hooks in ~/.git_hooks; forge units are inactive)"
    return f"other ({current})"


def cmd_doctor(args) -> int:
    problems = []
    current = config_get("core.hooksPath")
    mode = _mode(current)
    print(f"mode: {mode}")
    folder = hooks_dir()
    if mode != "forge":
        problems.append(f"core.hooksPath does not point at {folder} (run: githook-forge setup)")
    backup = config_get(BACKUP_KEY)
    if backup:
        print(f"previous hooks folder: {backup}" + (" (chained before units)" if mode == "forge" else ""))
        if mode != "forge":
            print(f"WARN: {BACKUP_KEY} is set but the forge is not active")
    missing = [h for h in KNOWN_HOOKS if not installer._is_ours(folder / h)]
    if missing:
        problems.append(f"trampolines missing in {folder}: {', '.join(missing)}")
    else:
        text = (folder / "pre-commit").read_text(encoding="utf-8")
        for var in ("PY=", "RUN="):
            value = next(line[len(var):].strip("'\"") for line in text.splitlines() if line.startswith(var))
            if not os.path.exists(value):
                problems.append(f"trampolines point at a missing file: {value}")
    local = subprocess.run(["git", "config", "--local", "core.hooksPath"],
                           capture_output=True, text=True).stdout.strip()
    if local:
        print(f"note: this repository sets its own core.hooksPath ({local}), so the forge does not run here")
    reg = Registry()
    try:
        units = reg.all()
    except RegistryError as e:
        units = []
        problems.append(str(e))
    for u in units:
        d = reg.unit_dir(u["name"])
        if not d.is_dir():
            problems.append(f"unit {u['name']}: folder missing")
        elif trust.tree_digest(d) != u["sha256"]:
            problems.append(f"unit {u['name']}: files changed since install (sha256 differs)")
        else:
            print(f"ok: unit {u['name']} {u['version']} ({u['state']})")
    print(f"registry: {len(units)} unit(s), fail_closed={reg.fail_closed()}")
    for p in problems:
        print(f"PROBLEM: {p}")
    return 1 if problems else 0


def cmd_tui(args) -> int:
    from .tui import run_tui
    return run_tui()


def cmd_dispatch(args) -> int:
    try:
        return dispatch(args.hook, args.args)
    except Exception as e:  # a broken forge follows the fail mode
        closed = Registry().fail_closed()
        print(f"[githook-forge] internal error: {e!r}; fail-{'closed: aborting' if closed else 'open: continuing'}.",
              file=sys.stderr)
        log_event({"event": "internal_error", "hook": args.hook, "error": repr(e)})
        return 2 if closed else 0


def cmd_setup(args) -> int:
    previous = installer.setup()
    print(f"dispatchers written to {hooks_dir()}; core.hooksPath set globally")
    if previous:
        print(f"core.hooksPath was {previous}; its hooks stay in the chain")
    return 0


def cmd_restore(args) -> int:
    previous = installer.restore()
    print(f"core.hooksPath is {previous} again" if previous else "core.hooksPath is unset again")
    return 0


def cmd_hooks_dir(args) -> int:
    print(hooks_dir())
    return 0


def cmd_verify(args) -> int:
    unit = load_and_validate(Path(args.path))
    print(f"ok: {unit.name} {unit.version} (profile={unit.profile}, hooks={', '.join(unit.hooks)})")
    return 0


def cmd_test(args) -> int:
    path = Path(args.target)
    trusted = args.trust
    if not path.is_dir():
        record = Registry().get(args.target)
        if not record:
            return _err(f"no such unit or folder: {args.target}")
        path = Registry().unit_dir(args.target)
        trusted = trusted or record.get("trusted", False)
    if load_and_validate(path).profile == "exec" and not trusted:
        return _err("this runs the unit's code; pass --trust after reviewing it")
    failed = False
    for name, problem in conformance.run_tests(path):
        print(f"FAIL {name}: {problem}" if problem else f"ok   {name}")
        failed = failed or bool(problem)
    return 1 if failed else 0


def cmd_init_unit(args) -> int:
    for f in conformance.init_unit(Path(args.path), args.profile, args.ci,
                                   hooks=args.hook, pattern=args.pattern,
                                   preset=args.preset, text=args.text,
                                   branch=args.branch, message=args.message):
        print(f"wrote {Path(args.path) / f}")
    return 0


def cmd_sign(args) -> int:
    print(f"wrote {trust.sign(Path(args.path), Path(args.key).expanduser())}")
    return 0


def cmd_trust(args) -> int:
    trust.add_signer(args.identity, Path(args.pubkey).expanduser())
    print(f"trusting signatures from {args.identity}")
    return 0


def cmd_config(args) -> int:
    reg = Registry()
    if args.setting == "fail-closed":
        reg.set_fail_closed(args.value == "on")
    elif args.setting == "debug":
        reg.set_debug(args.value == "on")
    elif args.setting == "diff-debug":
        reg.set_diff_debug(args.value == "on")
    print(f"{args.setting} {args.value}")
    return 0


def cmd_set(args) -> int:
    reg = Registry()
    if args.key == "priority":
        try:
            value = int(args.value)
        except ValueError:
            print(f"priority must be an integer, got {args.value!r}", file=sys.stderr)
            return 1
        if reg.set_priority(args.name, value):
            print(f"{args.name}: priority {value} (lower runs first)")
            for u in reg.all():
                print(f"  {u['priority']:>6}  {u['name']}")
            return 0
        print(f"no such unit: {args.name}", file=sys.stderr)
        return 1
    if args.key.startswith("hook="):
        hook = args.key[len("hook="):]
        if args.value not in ("disable", "enable"):
            print(f"value must be disable|enable, got {args.value!r}", file=sys.stderr)
            return 1
        try:
            ok = reg.set_hook_state(args.name, hook, disabled=(args.value == "disable"))
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 1
        if ok:
            state = "disabled" if args.value == "disable" else "enabled"
            print(f"{args.name}: hook {hook} {state}")
            off = reg.get(args.name).get("disabled_hooks", [])
            if off:
                print(f"  hooks off: {', '.join(off)}")
            return 0
        print(f"no such unit: {args.name}", file=sys.stderr)
        return 1
    print(f"unknown key: {args.key} (use priority or hook=<name>)", file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="githook-forge", description=__doc__)
    p.add_argument("--version", action="version", version=f"githook_forge {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_text=None):
        s = sub.add_parser(name, help=help_text)
        s.set_defaults(fn=fn)
        return s

    s = add("install", cmd_install, "install a unit from a path, github:owner/repo[@ref] or pypi:name[==version]")
    s.add_argument("source")
    s.add_argument("--trust", action="store_true", help="allow a unit that runs its own code")
    s.add_argument("--no-exec", action="store_true", help="install disabled, to review first")
    s.add_argument("--sandbox", action="store_true", help="run without network (and, on macOS, with limited writes)")
    s.add_argument("--require-signature", action="store_true")
    add("uninstall", cmd_uninstall, "remove a unit and its files").add_argument("name")
    s = add("enable", cmd_enable, "activate a unit")
    s.add_argument("name")
    s.add_argument("--trust", action="store_true")
    add("disable", cmd_disable, "deactivate a unit (files stay)").add_argument("name")
    add("list", cmd_list, "list installed units").add_argument("--json", action="store_true")
    s = add("update", cmd_update, "show, then apply, a newer version of a unit")
    s.add_argument("name")
    s.add_argument("--trust", action="store_true")
    s.add_argument("--yes", action="store_true")
    s = add("run", cmd_run, "manually dispatch a hook type")
    s.add_argument("hook")
    s.add_argument("args", nargs=argparse.REMAINDER)
    s = add("log", cmd_log, "show the execution log")
    s.add_argument("-n", "--last", type=int, default=None)
    s.add_argument("--hook", default=None)
    s.add_argument("--unit", default=None)
    s.add_argument("--since", default=None, help="30m, 2h, 7d or an ISO date/time")
    s.add_argument("--json", action="store_true")
    add("doctor", cmd_doctor, "check mode, trampolines, registry and unit files")
    add("tui", cmd_tui, "interactive manager (curses)")
    add("setup", cmd_setup, "(re)write dispatcher trampolines and set core.hooksPath")
    add("restore", cmd_restore, "give core.hooksPath its previous value")
    add("hooks-dir", cmd_hooks_dir, "print the forge's hooks folder")
    add("verify", cmd_verify, "check a unit's manifest").add_argument("path")
    s = add("test", cmd_test, "run conformance checks on a unit")
    s.add_argument("target", help="unit folder or installed unit name")
    s.add_argument("--trust", action="store_true")
    s = add("init-unit", cmd_init_unit, "create a starter unit")
    s.add_argument("path")
    s.add_argument("--profile", choices=PROFILES, default=None,
                   help="exec or text-transform; --pattern chooses its own")
    s.add_argument("--hook", action="append", default=None, metavar="HOOK",
                   help="hook the unit serves; repeat to serve several "
                        "(default: the pattern's own)")
    s.add_argument("--pattern", choices=sorted(templates.PATTERNS), default=None,
                   help="a ready-made pattern instead of the plain starter")
    s.add_argument("--preset", choices=sorted(templates.PRESETS), default=None,
                   help="a curated pattern with its options already filled in")
    s.add_argument("--text", action="append", default=None, metavar="TEXT",
                   help="text to add or the marker to block; OLD=NEW for transform")
    s.add_argument("--branch", action="append", default=None, metavar="NAME",
                   help="branch to protect (--pattern block-branch); repeatable")
    s.add_argument("--message", action="append", default=None, metavar="TEXT",
                   help="notice to print (--pattern notify)")
    s.add_argument("--ci", action="store_true")
    s = add("sign", cmd_sign, "sign a unit with an SSH key")
    s.add_argument("path")
    s.add_argument("--key", required=True)
    s = add("trust", cmd_trust, "trust a publisher's SSH public key")
    s.add_argument("identity")
    s.add_argument("pubkey")
    s = add("config", cmd_config, "settings")
    s.add_argument("setting", choices=["fail-closed", "debug", "diff-debug"])
    s.add_argument("value", choices=["on", "off"])
    s = add("set", cmd_set, "change a unit setting: set <name> priority <N> | set <name> hook=<hook> disable|enable")
    s.add_argument("name")
    s.add_argument("key")
    s.add_argument("value")
    s = add("dispatch", cmd_dispatch)    # internal, called by trampolines
    s.add_argument("hook")
    s.add_argument("args", nargs=argparse.REMAINDER)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "dispatch":
        return args.fn(args)
    try:
        return args.fn(args)
    except subprocess.CalledProcessError as e:
        detail = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return _err(f"error: {' '.join(map(str, e.cmd))} failed: {detail.strip()}")
    except (ValueError, OSError, RegistryError) as e:
        return _err(f"error: {e}")


if __name__ == "__main__":
    sys.exit(main())
