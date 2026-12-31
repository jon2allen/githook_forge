"""Starter units for `githook-forge init-unit --hook ... --pattern ...`.

Each pattern picks the least powerful profile that can express it: `transform`
ships no code at all (the forge applies literal replacements itself), while the
message and blocking patterns need a small `exec` program.

Everything here is a renderer: it returns {relative path: file contents} and
never touches the disk. `conformance.init_unit` writes the files.
"""
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Pattern:
    name: str
    profile: str                 # "exec" or "text-transform"
    hooks: tuple                 # hooks this pattern supports
    default_hook: str            # used when --hook is omitted
    option: str                  # "text" | "pairs" | "branch" | "message" | "none"
    mutating: bool = False
    continue_on_error: bool = False
    purpose: str = ""            # one line for the generated manifest


PATTERNS = {
    "append": Pattern("append", "exec", ("commit-msg", "prepare-commit-msg"),
                      "commit-msg", "text", mutating=True,
                      purpose="It adds text after the message, so it rewrites the "
                              "message file; `test` checks that."),
    "prefix": Pattern("prefix", "exec", ("commit-msg", "prepare-commit-msg"),
                      "commit-msg", "text", mutating=True,
                      purpose="It adds text before the message, so it rewrites the "
                              "message file; `test` checks that."),
    "transform": Pattern("transform", "text-transform",
                         ("pre-commit", "pre-merge-commit", "commit-msg"),
                         "commit-msg", "pairs", mutating=True,
                         purpose="It replaces literal strings; the forge rewrites "
                                 "the staged file or message itself."),
    "block-text": Pattern("block-text", "exec",
                          ("pre-commit", "pre-merge-commit", "commit-msg"),
                          "pre-commit", "text",
                          purpose="It only blocks: nothing is written anywhere."),
    "block-branch": Pattern("block-branch", "exec", ("pre-push", "pre-rebase"),
                            "pre-push", "branch",
                            purpose="It only blocks: nothing is written anywhere."),
    "commit-summary": Pattern("commit-summary", "exec", ("post-commit",),
                              "post-commit", "none", continue_on_error=True,
                              purpose="Post-hooks cannot block; failures are ignored."),
    "notify": Pattern("notify", "exec",
                      ("post-commit", "post-merge", "post-checkout"),
                      "post-commit", "message", continue_on_error=True,
                      purpose="Post-hooks cannot block; failures are ignored."),
}

# The one replacement a `transform` unit starts with. It keeps the generated
# manifest valid (`verify` rejects a unit that matches nothing) and is marked in
# the file as an example to replace.
EXAMPLE_PAIR = ("\u2014", "-")


def _py(value: str) -> str:
    """A Python string literal, so user text can never break the generated file.

    JSON's string escapes are a subset of Python's, and this keeps the settings
    block readable (double quotes, real non-ASCII characters).
    """
    return json.dumps(value, ensure_ascii=False)


def _toml(value: str) -> str:
    """A TOML basic string. JSON's escape set is a subset of TOML's."""
    return json.dumps(value, ensure_ascii=False)


def _py_tuple(values) -> str:
    """A Python tuple literal for a settings block."""
    items = ", ".join(_py(value) for value in values)
    return f"({items},)" if len(values) == 1 else f"({items})"


def _hook_error(pattern: str, hook: str, spec: Pattern) -> ValueError:
    return ValueError(
        f"--pattern {pattern} is not supported for {hook}. "
        f"Supported hooks: {', '.join(spec.hooks)}. Choose a hook-compatible pattern."
    )


_FLAGS = {"text": "--text", "pairs": "--text OLD=NEW", "branch": "--branch",
          "message": "--message", "none": ""}


def _option_key(spec: Pattern) -> str:
    """The CLI option a pattern reads; `pairs` is spelled --text on the line."""
    return "text" if spec.option == "pairs" else spec.option


def _option_error(pattern: str, spec: Pattern, given) -> ValueError | None:
    wrong = sorted(key for key in given if key != _option_key(spec))
    if not wrong:
        return None
    wanted = _FLAGS[spec.option] or "no options"
    return ValueError(
        f"--pattern {pattern} takes {wanted}, not "
        f"{', '.join('--' + key for key in wrong)}. Check the pattern's options."
    )


def _parse_pairs(pattern: str, texts) -> dict:
    """Parse repeated --text old=new values for the `transform` pattern."""
    pairs = {}
    for item in texts or ():
        if "=" not in item:
            raise ValueError(f"--pattern {pattern} takes --text OLD=NEW, got {item!r}")
        old, new = item.split("=", 1)
        if not old:
            raise ValueError(f"--pattern {pattern} needs text before '=', got {item!r}")
        pairs[old] = new
    return pairs or {EXAMPLE_PAIR[0]: EXAMPLE_PAIR[1]}


def _one_text(pattern: str, texts, flag: str = "--text") -> str:
    """A single value, or "" when the flag was left out."""
    if not texts:
        return ""
    if len(texts) > 1:
        raise ValueError(f"--pattern {pattern} takes one {flag}; {len(texts)} were given")
    if not texts[0]:
        raise ValueError(f"{flag} must not be empty; leave the flag out to get an empty setting")
    return texts[0]


def _branches(pattern: str, values) -> tuple:
    """Branch names for `block-branch`, without the refs/heads/ prefix."""
    names = []
    for item in values or ():
        name = item[11:] if item.startswith("refs/heads/") else item
        if not name or name.split() != [name]:
            raise ValueError(f"--branch needs a branch name, got {item!r}")
        if name not in names:
            names.append(name)
    return tuple(names)


_EXEC_MANIFEST = """\
# Generated by `githook-forge init-unit --pattern {pattern}`.
# {purpose}
# Edit the USER SETTINGS block in hook.py, then run:
#   githook-forge verify . && githook-forge test . --trust
schema = 1
name = "{name}"
version = "0.1.0"
profile = "exec"
hooks = ["{hook}"]
priority = 100
mutating = {mutating}
continue_on_error = {continue_on_error}
entry = "hook.py"
"""

_TRANSFORM_MANIFEST = """\
# Generated by `githook-forge init-unit --pattern transform`.
# This unit ships no code: the forge applies the replacements below itself, so it
# installs without --trust. Edit the map, then run:
#   githook-forge verify . && githook-forge test .
schema = 1
name = "{name}"
version = "0.1.0"
profile = "text-transform"
hooks = ["{hook}"]
priority = 100
mutating = true

[transform]
mode = "map"
# "text to find" = "replacement"; an empty replacement deletes it. The example
# pair below is a placeholder: replace it with your own replacements.
# The forge skips binary files and refuses files with unstaged edits or files
# committed with `git commit <path>`. Exempt paths in .gitattributes with:
#   <glob> -{name}
replace_map = {{ {pairs} }}
"""

_APPEND_ENTRY = '''\
#!/usr/bin/env python3
"""__HOOK__: add the configured text after the commit message.

Hook: __HOOK__
Input: argv[1] is the commit message file.
Safety: an empty message stays empty so git can still abort the commit; git's
comments and the `commit -v` scissors section are left alone; a message that
already contains the text is not touched, so repeated runs add nothing.
"""
import sys
from pathlib import Path

# ================= USER SETTINGS =================
TEXT = __TEXT__
BLANK_LINES_BEFORE = 1
# ================= END USER SETTINGS =================
#
# Everything below is implementation: edit it only for advanced behavior.


def message_end(lines):
    """Index just past the last line that belongs to the message."""
    end = len(lines)
    for i, line in enumerate(lines):
        if line.startswith("#") and ">8" in line:
            end = i
            break
    while end and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1
    return end


def already_present(message_lines, block):
    """True if the stripped block already appears in the message lines."""
    want = [line.strip() for line in block]
    have = [line.strip() for line in message_lines]
    for i in range(len(have) - len(want) + 1):
        if have[i:i + len(want)] == want:
            return True
    return False


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: hook.py <commit-msg-file>", file=sys.stderr)
        return 2
    block = TEXT.splitlines()
    if not any(line.strip() for line in block):
        return 0                         # nothing configured yet
    path = Path(sys.argv[1])
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return 0                         # not UTF-8 text: leave it alone
    end = message_end(lines)
    if not end:
        return 0                         # empty message: let git abort it
    if already_present(lines[:end], block):
        return 0                         # idempotent
    lines[end:end] = [""] * BLANK_LINES_BEFORE + block
    path.write_text("\\n".join(lines) + "\\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_PREFIX_ENTRY = '''\
#!/usr/bin/env python3
"""__HOOK__: add the configured text before the commit message.

Hook: __HOOK__
Input: __INPUT__
Safety: an empty message stays empty so git can still abort the commit, even when
the file already holds git's comment block; a message that already starts with
the text is not touched.
"""
import sys
from pathlib import Path

# ================= USER SETTINGS =================
TEXT = __TEXT__
SOURCES = __SOURCES__
# ================= END USER SETTINGS =================
#
# SOURCES narrows the hook to some `prepare-commit-msg` sources (argv[2])__SOURCE_HINT__
#
# Everything below is implementation: edit it only for advanced behavior.


def message_end(lines):
    """Index just past the last line that belongs to the message."""
    end = len(lines)
    for i, line in enumerate(lines):
        if line.startswith("#") and ">8" in line:
            end = i
            break
    while end and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1
    return end


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: hook.py <commit-msg-file>", file=sys.stderr)
        return 2
    if not TEXT:
        return 0                         # nothing configured yet
    source = sys.argv[2] if len(sys.argv) > 2 else ""
    if SOURCES and source not in SOURCES:
        return 0                         # not a source this hook touches
    path = Path(sys.argv[1])
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return 0                         # not UTF-8 text: leave it alone
    if not message_end(text.splitlines()):
        return 0                         # no message yet: let git abort it
    if text.startswith(TEXT):
        return 0                         # already prefixed
    path.write_text(TEXT + text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_PREPARE_NOTE = (
    ".\n"
    "# The empty editor buffer arrives with no source argument, so it is never\n"
    "# prefixed and an empty commit can still be aborted. `template` is skipped\n"
    "# for the same reason; merge and squash messages are left alone."
)
_NO_SOURCE_NOTE = ". commit-msg has no source argument, so nothing is filtered."

_BLOCK_TEXT_STAGED = '''\
#!/usr/bin/env python3
"""__HOOK__: block the commit when a staged file contains the marker.

Hook: __HOOK__
Input: NUL-delimited staged paths on stdin (githook-forge supplies them).
Safety: reads the staged copy, not the working file; skips submodules, binary
blobs and anything larger than MAX_BYTES; never writes.
"""
import os
import subprocess
import sys

# ================= USER SETTINGS =================
MARKER = __TEXT__        # empty means "block nothing"
MAX_BYTES = 5 * 1024 * 1024
# ================= END USER SETTINGS =================
#
# Everything below is implementation: edit it only for advanced behavior.


def staged_blob(path):
    """:path is the staged copy. None when it has no blob, e.g. a submodule."""
    size = subprocess.run(["git", "cat-file", "-s", f":{path}"], capture_output=True)
    if size.returncode != 0 or int(size.stdout.strip() or 0) > MAX_BYTES:
        return None
    blob = subprocess.run(["git", "cat-file", "blob", f":{path}"], capture_output=True)
    return blob.stdout if blob.returncode == 0 else None


def main() -> int:
    if not MARKER:
        return 0                         # nothing configured yet
    wanted = os.fsencode(MARKER)
    hits = []
    for item in sys.stdin.buffer.read().split(b"\\0"):
        if not item:
            continue
        path = os.fsdecode(item)
        blob = staged_blob(path)
        if blob is None or b"\\0" in blob:
            continue                     # submodule or binary: not text
        if wanted in blob:
            hits.append(path)
    if hits:
        print(f"blocked: {MARKER!r} in {', '.join(hits)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_BLOCK_TEXT_MESSAGE = '''\
#!/usr/bin/env python3
"""commit-msg: block the commit when the message contains the marker.

Hook: commit-msg
Input: argv[1] is the commit message file.
Safety: only the message counts. Git's comments and the `commit -v` scissors
section are ignored, so a marker inside the displayed diff cannot block anything.
"""
import sys
from pathlib import Path

# ================= USER SETTINGS =================
MARKER = __TEXT__        # empty means "block nothing"
# ================= END USER SETTINGS =================
#
# Everything below is implementation: edit it only for advanced behavior.


def message_end(lines):
    """Index just past the last line that belongs to the message."""
    end = len(lines)
    for i, line in enumerate(lines):
        if line.startswith("#") and ">8" in line:
            end = i
            break
    while end and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1
    return end


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: hook.py <commit-msg-file>", file=sys.stderr)
        return 2
    if not MARKER:
        return 0                         # nothing configured yet
    path = Path(sys.argv[1])
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return 0                         # not text we can judge
    message = "\\n".join(lines[:message_end(lines)])
    if MARKER in message:
        print(f"blocked: the message contains {MARKER!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_BLOCK_BRANCH_PUSH = '''\
#!/usr/bin/env python3
"""pre-push: refuse to update or delete a protected branch.

Hook: pre-push
Input: argv[1] remote name, argv[2] remote URL, and one line per ref on stdin:
       <local ref> <local sha> <remote ref> <remote sha>
Safety: reads only. A delete arrives as a "(delete)" local ref with an all-zero
local sha, so it is handled the same way as an update.
"""
import sys

# ================= USER SETTINGS =================
BRANCHES = __BRANCHES__      # short branch names
# ================= END USER SETTINGS =================
#
# Everything below is implementation: edit it only for advanced behavior.


def short(ref):
    """'refs/heads/main' -> 'main'. Anything that is not a branch is ignored."""
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ""


def main() -> int:
    if not BRANCHES:
        return 0                         # nothing configured yet
    remote = sys.argv[1] if len(sys.argv) > 1 else "the remote"
    blocked = []
    for line in sys.stdin.read().splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        local_ref, local_sha, remote_ref = fields[0], fields[1], fields[2]
        branch = short(remote_ref)
        if branch in BRANCHES:
            deleting = local_ref == "(delete)" or not local_sha.strip("0")
            blocked.append(f"{branch} ({'delete' if deleting else 'update'})")
    if blocked:
        print(f"blocked: refusing to push to {', '.join(blocked)} on {remote}. "
              f"Protected branches: {', '.join(BRANCHES)}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_BLOCK_BRANCH_REBASE = '''\
#!/usr/bin/env python3
"""pre-rebase: refuse to rebase a protected branch.

Hook: pre-rebase
Input: argv[1] upstream; argv[2] the branch being rebased, when one was named.
Safety: reads only; falls back to the current branch when argv[2] is missing.
"""
import subprocess
import sys

# ================= USER SETTINGS =================
BRANCHES = __BRANCHES__      # short branch names
# ================= END USER SETTINGS =================
#
# Everything below is implementation: edit it only for advanced behavior.


def current_branch():
    out = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                         capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else ""


def main() -> int:
    if not BRANCHES:
        return 0                         # nothing configured yet
    branch = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] else current_branch()
    if branch in BRANCHES:
        print(f"blocked: rebasing {branch} is not allowed. "
              f"Protected branches: {', '.join(BRANCHES)}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_COMMIT_SUMMARY_ENTRY = '''\
#!/usr/bin/env python3
"""post-commit: print a short summary of the commit that was just made.

Hook: post-commit
Input: none.
Safety: post-hooks cannot block; this always exits 0.
"""
import subprocess

# ================= USER SETTINGS =================
SHOW_STAT = True         # add the "N files changed" line
# ================= END USER SETTINGS =================
#
# Everything below is implementation: edit it only for advanced behavior.


def main() -> int:
    args = ["git", "show", "--oneline", "--no-color"]
    if SHOW_STAT:
        args.append("--shortstat")
    out = subprocess.run(args + ["HEAD"], capture_output=True, text=True)
    if out.returncode == 0 and out.stdout.strip():
        print(out.stdout.rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_NOTIFY_ENTRY = '''\
#!/usr/bin/env python3
"""__HOOK__: print a notice when git finishes.

Hook: __HOOK__
Input: __INPUT__
Safety: post-hooks cannot block; this always exits 0.
"""
import sys

# ================= USER SETTINGS =================
MESSAGE = __TEXT__
__EXTRA_SETTING__
# ================= END USER SETTINGS =================
#
# Everything below is implementation: edit it only for advanced behavior.


def main() -> int:
    if not MESSAGE:
        return 0                         # nothing configured yet
__EXTRA_CHECK__
    print(MESSAGE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

_SWITCH_SETTING = "BRANCH_SWITCH_ONLY = True    # skip file checkouts"
_SWITCH_CHECK = ("    if BRANCH_SWITCH_ONLY and (len(sys.argv) < 4 or sys.argv[3] != \"1\"):\n"
                 "        return 0                         # file checkout, not a branch switch")
_NO_SWITCH_SETTING = "# This hook has no checkout flag, so the notice always prints."
_NO_SWITCH_CHECK = "    # nothing to filter for this hook"

_NOTIFY_INPUT = {
    "post-commit": "none.",
    "post-merge": "argv[1] is 1 after a squash merge, 0 otherwise.",
    "post-checkout": "argv[1] previous HEAD, argv[2] new HEAD, argv[3] is 1 for a "
                     "branch switch.",
}


def render(name: str, *, pattern: str, hook: str | None = None,
           profile: str | None = None, text=None, branch=None,
           message=None) -> dict:
    """Return {relative path: contents} for one generated unit."""
    if pattern not in PATTERNS:
        raise ValueError(f"unknown pattern: {pattern!r} (choose from {', '.join(PATTERNS)})")
    spec = PATTERNS[pattern]
    hook = hook or spec.default_hook
    if hook not in spec.hooks:
        raise _hook_error(pattern, hook, spec)
    if profile and profile != spec.profile:
        raise ValueError(
            f"--pattern {pattern} generates a {spec.profile} unit, not {profile}. "
            f"Drop --profile (or pass --profile {spec.profile})."
        )
    given = {"text": text, "branch": branch, "message": message}
    problem = _option_error(pattern, spec, [key for key, value in given.items() if value])
    if problem:
        raise problem
    name = name.lower().replace(" ", "-")

    if pattern == "transform":
        pairs = ", ".join(f"{_toml(old)} = {_toml(new)}"
                          for old, new in _parse_pairs(pattern, text).items())
        return {"githook_forge.toml": _TRANSFORM_MANIFEST.format(
            name=name, hook=hook, pairs=pairs)}

    manifest = _EXEC_MANIFEST.format(
        pattern=pattern, purpose=spec.purpose, name=name, hook=hook,
        mutating="true" if spec.mutating else "false",
        continue_on_error="true" if spec.continue_on_error else "false")
    return {"githook_forge.toml": manifest, "hook.py": _entry(pattern, hook, text,
                                                              branch, message)}


def _entry(pattern: str, hook: str, text, branch, message) -> str:
    if pattern == "append":
        return (_APPEND_ENTRY
                .replace("__HOOK__", hook)
                .replace("__TEXT__", _py(_one_text(pattern, text))))
    if pattern == "prefix":
        prepare = hook == "prepare-commit-msg"
        return (_PREFIX_ENTRY
                .replace("__HOOK__", hook)
                .replace("__TEXT__", _py(_one_text(pattern, text)))
                .replace("__SOURCES__", '("message", "commit")' if prepare else "()")
                .replace("__SOURCE_HINT__", _PREPARE_NOTE if prepare else _NO_SOURCE_NOTE)
                .replace("__INPUT__", "argv[1] is the commit message file; argv[2] is the source."
                         if prepare else "argv[1] is the commit message file."))
    if pattern == "block-text":
        template = _BLOCK_TEXT_MESSAGE if hook == "commit-msg" else _BLOCK_TEXT_STAGED
        return template.replace("__HOOK__", hook).replace(
            "__TEXT__", _py(_one_text(pattern, text)))
    if pattern == "block-branch":
        template = _BLOCK_BRANCH_PUSH if hook == "pre-push" else _BLOCK_BRANCH_REBASE
        return template.replace("__BRANCHES__", _py_tuple(_branches(pattern, branch)))
    if pattern == "commit-summary":
        return _COMMIT_SUMMARY_ENTRY
    if pattern == "notify":
        checkout = hook == "post-checkout"
        return (_NOTIFY_ENTRY
                .replace("__HOOK__", hook)
                .replace("__TEXT__", _py(_one_text(pattern, message, "--message")))
                .replace("__INPUT__", _NOTIFY_INPUT[hook])
                .replace("__EXTRA_SETTING__", _SWITCH_SETTING if checkout else _NO_SWITCH_SETTING)
                .replace("__EXTRA_CHECK__", _SWITCH_CHECK if checkout else _NO_SWITCH_CHECK))
    raise ValueError(f"no renderer for pattern {pattern!r}")   # pragma: no cover
