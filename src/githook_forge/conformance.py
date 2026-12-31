"""Authoring tools: verify a unit, run its conformance checks, start a new one."""
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from . import templates
from .dispatcher import run_unit
from .manifest import MANIFEST_NAME, STAGED_HOOKS, load_and_validate

SAMPLE = "fixture line \u2014 done \u2705 \U0001F389\n"
MESSAGE_HOOKS = ("commit-msg", "prepare-commit-msg")   # get an empty-message check


@contextmanager
def _scratch_repo():
    """A throwaway repo with its own HOME and git config."""
    saved, cwd = dict(os.environ), os.getcwd()
    with tempfile.TemporaryDirectory(prefix="githook_forge-test-") as tmp:
        repo = Path(tmp).resolve() / "repo"
        home = repo.parent / "home"
        home.mkdir()
        try:
            for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
                os.environ.pop(key, None)
            os.environ.update(HOME=str(home), GIT_CONFIG_GLOBAL=str(home / "gitconfig"),
                              GIT_CONFIG_NOSYSTEM="1", GITHOOK_FORGE_HOME=str(home / "forge"),
                              GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                              GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            os.chdir(repo)
            subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "initial"], check=True)
            subprocess.run(["git", "update-ref", "ORIG_HEAD", "HEAD"], check=True)    # for post-merge
            yield repo
        finally:
            os.chdir(cwd)
            os.environ.clear()
            os.environ.update(saved)


def _state(*files) -> tuple:
    index = subprocess.run(["git", "ls-files", "-s"], capture_output=True, check=True).stdout
    return (index, *[f.read_bytes() if f.is_file() else None for f in files])


def _check(record: dict, unit_dir: Path, hook: str, args: list, stdin, files: list) -> str | None:
    """Run twice. Returns a problem description, or None."""
    env = dict(os.environ, GITHOOK_FORGE_HOOK=hook, GITHOOK_FORGE_CHAIN=hook)
    before = _state(*files)
    first = run_unit(record, unit_dir, hook, args, stdin, env)
    after = _state(*files)
    second = run_unit(record, unit_dir, hook, args, stdin, env)
    if hook.startswith("post-") and (first or second):
        return f"post-* hooks cannot block anything; expected exit 0, got {first or second}"
    if first not in (0, 1, 2) or second not in (0, 1, 2):
        return f"exit codes must be 0, 1 or 2 (got {first}, then {second})"
    if not record["mutating"] and after != before:
        return "changed files although mutating = false"
    if _state(*files) != after:
        return "not idempotent: a second run changed things again"
    return None


def run_tests(unit_dir: Path) -> list:
    """Returns [(check name, problem or None)]. Runs the unit's code."""
    unit_dir = unit_dir.resolve()
    unit = load_and_validate(unit_dir)
    record = asdict(unit)
    results = []
    for hook in unit.hooks:
        custom = unit_dir / "tests" / "fixtures" / hook
        content = custom.read_bytes() if custom.is_file() else None
        with _scratch_repo() as repo:
            args, stdin, files = [], b"", []
            if hook in STAGED_HOOKS:
                sample = repo / "sample.txt"
                sample.write_bytes(content or SAMPLE.encode())
                subprocess.run(["git", "add", "sample.txt"], check=True)
                stdin, files = None, [sample]
            elif hook in ("commit-msg", "prepare-commit-msg"):
                message = repo / ".git" / "COMMIT_EDITMSG"
                message.write_bytes(content or SAMPLE.encode())
                args = [str(message)] + (["message"] if hook == "prepare-commit-msg" else [])
                files = [message]
            elif hook == "pre-push":
                args = ["origin", "https://example.com/repo.git"]
                zero = "0" * 40
                stdin = content or f"refs/heads/topic {zero} refs/heads/topic {zero}\n".encode()
            elif hook == "post-checkout":
                head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
                args = [head, head, "1"]
            elif hook == "post-merge":
                args = ["0"]
            elif hook == "pre-rebase":
                args = ["main"]
            try:
                results.append((hook, _check(record, unit_dir, hook, args, stdin, files)))
                if hook in MESSAGE_HOOKS:
                    message.write_bytes(b"")
                    run_unit(record, unit_dir, hook, args, b"", dict(os.environ, GITHOOK_FORGE_HOOK=hook))
                    left = message.read_bytes().strip()
                    results.append((f"{hook}, empty message",
                                    "added text to an empty message, so git cannot abort" if left else None))
            except (OSError, subprocess.CalledProcessError, ValueError) as e:
                results.append((hook, f"could not run: {e}"))
    return results


_EXEC_MANIFEST = """schema = 1
name = "{name}"
version = "0.1.0"
profile = "exec"
hooks = ["commit-msg"]
priority = 100
mutating = false
continue_on_error = false
entry = "hook.py"
"""

_TRANSFORM_MANIFEST = """schema = 1
name = "{name}"
version = "0.1.0"
profile = "text-transform"
hooks = ["pre-commit", "commit-msg"]
priority = 100
mutating = true

[transform]
mode = "strip"                       # strip | space | map
strip_ranges = [[0x1F300, 0x1FAFF]]  # inclusive codepoint ranges
"""

_ENTRY = '''#!/usr/bin/env python3
"""commit-msg: block a message that says WIP."""
import sys
from pathlib import Path


def main() -> int:
    if "WIP" in Path(sys.argv[1]).read_text(encoding="utf-8"):
        print("blocked: message says WIP", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_WORKFLOW = """name: unit
on: [push, pull_request]
jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      # Adjust if githook-forge is published somewhere else.
      - run: pip install "git+https://github.com/jon2allen/githook_forge"
      - run: githook-forge verify .
      - run: githook-forge test . --trust
"""


def init_unit(folder: Path, profile: str | None = None, ci: bool = False,
              hooks: list | None = None, pattern: str | None = None,
              preset: str | None = None, text: list | None = None,
              branch: list | None = None, message: list | None = None) -> list:
    """Write a starter unit. Existing files are never overwritten.

    With no `pattern` and no `preset`, the original two starters are written
    exactly as before (`--profile exec|text-transform`). Otherwise `templates`
    renders one, and `--hook` may name several hooks for a single unit.

    A pattern whose setting was left out still writes a working (inert) unit, so
    its "this does nothing until you fill it in" note goes to stderr.
    """
    folder = Path(folder)
    name = folder.resolve().name.lower().replace(" ", "-")
    notes = ()
    if pattern is not None or preset is not None or hooks is not None:
        if pattern is None and preset is None:
            raise ValueError("--hook needs --pattern or --preset")
        rendered = templates.render(name, pattern=pattern, preset=preset, hooks=hooks,
                                    profile=profile, text=text, branch=branch,
                                    message=message)
        files, notes = rendered.files, rendered.warnings
    else:
        profile = profile or "exec"
        template = _TRANSFORM_MANIFEST if profile == "text-transform" else _EXEC_MANIFEST
        files = {MANIFEST_NAME: template.format(name=name)}
        if profile == "exec":
            files["hook.py"] = _ENTRY
    if ci:
        files[".github/workflows/unit.yml"] = _WORKFLOW
    existing = [f for f in files if (folder / f).exists()]
    if existing:
        raise ValueError(f"already exists: {', '.join(existing)}")
    for rel, text in files.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        if rel == "hook.py":
            target.chmod(0o755)
    load_and_validate(folder)
    for setting, flag, effect in notes:
        print(f"note: {setting} is empty, so this unit {effect}. Set it in "
              f"{folder / 'hook.py'}, or regenerate with {flag}.", file=sys.stderr)
    return sorted(files)
