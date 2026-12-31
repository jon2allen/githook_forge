# Building a githook-forge unit (SKILLS.md)

This is the authoring guide for 3rd-party units ("githooks") that `githook-forge`
installs and dispatches. Read it before publishing a unit repo.

> Unit code runs on the machine of whoever installs it. `text-transform` units ship
> no code; `exec` units must be reviewed and installed with `--trust`.

## 1. What a unit is

A unit is a directory (usually a git repo root):

```
my-unit/
├── githook_forge.toml     # required manifest, schema v1
├── <entry>                # profile = "exec" only
└── tests/fixtures/<hook>  # optional input for `githook-forge test`
```

Start one, then install it:

```bash
githook-forge init-unit my-unit --ci                       # exec
githook-forge init-unit my-unit --profile text-transform   # no code
githook-forge install --trust ./my-unit
githook-forge install --trust github:yourname/my-unit[@ref]
```

For the three common message jobs, ask for a pattern instead of writing the script
yourself. The generator fills in the manifest, the safety rules and a settings
block:

```bash
# Add a line after the message (exec: no code-free way to add text yet).
githook-forge init-unit signature --pattern append --text "Crafted by Jon Allen"

# Prefix messages that arrive with -m/-F (prepare-commit-msg, guarded).
githook-forge init-unit branch-prefix --pattern prefix \
    --hook prepare-commit-msg --text "[ABC-1] "

# Replace literal strings: a text-transform unit, so no code and no --trust.
githook-forge init-unit cleaner --pattern transform --text "WIP=draft" --text "TODO="
```

A blocker and two post-hooks are generated the same way:

```bash
# Refuse commits that stage a file containing a marker.
githook-forge init-unit no-marker --pattern block-text \
    --hook pre-commit --text "DO NOT COMMIT"

# Refuse pushes that update or delete a protected branch (repeatable --branch).
githook-forge init-unit protect-main --pattern block-branch --branch main

# Print something after a commit or a branch switch.
githook-forge init-unit summary --pattern commit-summary
githook-forge init-unit notice --pattern notify --hook post-checkout \
    --message "switched branches - rerun your setup"
```

Repeat `--hook` to serve several hooks from one unit; the generated entry reads
`GITHOOK_FORGE_HOOK` (set by the dispatcher) to tell them apart:

```bash
# Sign both message hooks with one unit.
githook-forge init-unit signature --pattern append \
    --hook commit-msg --hook prepare-commit-msg --text "Crafted by Jon Allen"

# Block the same marker in staged files and in the message.
githook-forge init-unit guard --pattern block-text \
    --hook pre-commit --hook commit-msg --text "DO NOT COMMIT"
```

Leaving the setting out writes a valid but inert unit, so `init-unit` prints a
`note:` naming the empty setting and how to fill it. Take it seriously: an
unconfigured `block-text` or `block-branch` allows everything, and `verify` and
`test` cannot tell the difference.

Four presets fill in a whole pattern: `append-signature`, `no-wip`, `protect-main`
and `commit-summary`, for example `githook-forge init-unit signature --preset
append-signature`. Any option the preset accepts can still be passed, and
`--preset` cannot be combined with `--pattern`/`--hook`/`--profile`.

`--hook` defaults to the pattern's own hook, and `--profile` is not needed because
the pattern picks it (`transform` is the only no-code pattern). Coverage:

| Pattern | Hooks | Option |
|---|---|---|
| `append`, `prefix` | `commit-msg`, `prepare-commit-msg` | `--text` |
| `transform` | `commit-msg`, `pre-commit`, `pre-merge-commit` | `--text OLD=NEW`, repeatable |
| `block-text` | `pre-commit`, `pre-merge-commit`, `commit-msg` | `--text` (the marker) |
| `block-branch` | `pre-push`, `pre-rebase` | `--branch NAME`, repeatable |
| `commit-summary` | `post-commit` | none |
| `notify` | `post-commit`, `post-merge`, `post-checkout` | `--message` |

Generated `prefix` units guard on the message source: they prefix
`message` (`-m`/`-F`) and `commit` (reuse/amend) sources, skip editor,
merge, and template sources, and do nothing when the message already
starts with the prefix text (idempotent). Verified in
[docs/hook-tests.md](docs/hook-tests.md).

Anything else stays hand-written.

`github:` without `@ref` takes the latest release, or the default branch if there is
none. A sdist on PyPI that ships the manifest installs as `pypi:name[==version]`.
From a local git checkout, files that git ignores are not copied.

## 2. The manifest (schema v1)

```toml
schema = 1
name = "my-unit"                 # [a-z0-9][a-z0-9._-]*
version = "1.0.0"                # X.Y.Z, same as the release tag without "v"
profile = "exec"                 # default; or "text-transform"
hooks = ["pre-commit", "commit-msg"]
priority = 100                   # lower runs first; ties break by name
mutating = false                 # rewrites staged files / the message file
continue_on_error = false        # true: a failure does not stop the chain
entry = "hook.py"                # exec only; must be inside the unit
timeout = 300                    # seconds, exec only
```

Field types are checked: `"false"` in quotes is an error.

Hook types: `pre-commit`, `pre-merge-commit`, `commit-msg`, `prepare-commit-msg`,
`pre-push`, `post-commit`, `post-merge`, `post-checkout`, `pre-rebase`.

## 3. Profiles: choose the least powerful one

### `profile = "text-transform"`

No code. The forge applies your `[transform]` block, so the unit cannot read files,
open sockets or start processes. Hooks: `pre-commit`, `pre-merge-commit`,
`commit-msg`.

```toml
[transform]
mode = "map"                          # strip | space | map
strip_ranges = [[0x1F300, 0x1FAFF]]   # inclusive codepoint ranges
replace_map = { "\u2705" = "[ok]" }    # map mode only
max_input_bytes = 1048576             # larger files are skipped
```

- `strip` deletes matches, `space` replaces a run of them with one space, `map`
  applies `replace_map` and deletes the rest of the ranges.
- No regular expressions. A `replace_map` value may not contain something that
  would be transformed again.
- With `mutating = true` the file is fixed and re-staged, unless it has unstaged
  edits or you used `git commit <path>`; then the commit is rejected.
  With `mutating = false` the unit only rejects.
- Users exempt paths in `.gitattributes`: `docs/** -my-unit`.
- The message below the `commit -v` scissors line is left alone.

### `profile = "exec"`

`entry` runs as a subprocess: `.py` files under the forge's Python, anything else
must be executable.

- Environment: reduced to `PATH`, `HOME`, locale, `GIT_*` and `GITHOOK_FORGE_*`
  (`GITHOOK_FORGE_HOOK`, `GITHOOK_FORGE_UNIT`, `GITHOOK_FORGE_CHAIN`). API tokens
  are not passed on.
- `pre-commit` and `pre-merge-commit`: stdin is the NUL-delimited staged paths
  (deletions excluded). The unit runs even when the list is empty.
- `mutating = true`: the forge stages the files you changed. A change to a file
  with unstaged edits, or during `git commit <path>`, is undone and the commit is
  rejected. A script that stages its own fixes should say `mutating = false`.
- `pre-merge-commit`: git leaves changes made here out of the merge commit, so the
  forge stops the merge and the user runs `git commit`.
- `commit-msg`: argv[1] is the message file.
- `pre-push`: stdin is git's ref lines; every script gets all of them.
- Write nothing inside your own unit folder: a changed unit is not run.

Exit codes: `0` continue, `1` block, `2` internal error. Keep units **idempotent**.

## 4. Chaining convention

The repository's own hook runs first, then the user's previous hooks folder, then
units sorted by `(priority, name)`. The first failure stops the chain unless that
unit sets `continue_on_error`. Do not assume you run first or last. You do not need
to call repo-local hooks yourself: the forge runs them once and sets
`GIT_LOCAL_HOOK_RAN` / `GIT_LOCAL_COMMIT_MSG_RAN`.

A script that also works standalone can ship a small entry that runs the hook of
the same name:

```sh
#!/bin/sh
exec "$(cd "$(dirname "$0")" && pwd)/$GITHOOK_FORGE_HOOK" "$@"
```

## 5. Example units

Each unit lives in its own directory with a `githook_forge.toml` and `hook.py`
(install with `githook-forge install --trust ./<unit-dir>`).

These are the hand-written versions of what `init-unit --pattern ...` generates,
so start with the generator and come back when you need behaviour it does not
cover. `pre-merge-commit` takes the same input as `pre-commit`, so the first
example below serves both.

### `pre-commit` - block staged files containing a marker

Staged paths arrive NUL-delimited on stdin (deletions excluded). Check the staged
copy, not the working file: the two can differ.

```toml
schema = 1
name = "no-do-not-commit"
version = "1.0.0"
hooks = ["pre-commit"]
priority = 100
mutating = false
continue_on_error = false
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Block commits if any staged file contains 'DO NOT COMMIT'."""
import os
import subprocess
import sys

MARKER = "DO NOT COMMIT"


def main() -> int:
    raw = sys.stdin.buffer.read()
    paths = [os.fsdecode(p) for p in raw.split(b"\0") if p]
    hits = []
    for p in paths:
        # ":path" is the staged copy. Submodule entries have no blob and are skipped.
        blob = subprocess.run(["git", "cat-file", "blob", f":{p}"], capture_output=True)
        if blob.returncode == 0 and MARKER.encode() in blob.stdout:
            hits.append(p)
    if hits:
        print(f"blocked: found {MARKER!r} in {', '.join(hits)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### `commit-msg` - append a line to commit messages

`argv[1]` is the commit message file. Leave an empty message empty, so git can
still abort the commit, and add lines above git's comment block. This is what
`init-unit --pattern append --text "..."` writes; keep reading only if you need
to change the behaviour, not just the line.

```toml
schema = 1
name = "created-by"
version = "1.0.0"
hooks = ["commit-msg"]
priority = 100
mutating = true
continue_on_error = false
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Append 'created by user@example.com' to a commit message if not present."""
import sys
from pathlib import Path

LINE = "created by user@example.com"


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: hook.py <commit-msg-file>", file=sys.stderr)
        return 2

    msg_path = Path(sys.argv[1])
    lines = msg_path.read_text(encoding="utf-8").splitlines()

    # The message ends before the `commit -v` scissors line and git's comments.
    end = next((i for i, line in enumerate(lines)
                if line.startswith("#") and ">8" in line), len(lines))
    while end and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1

    # Do nothing if the message is empty or (idempotent) already has the line.
    if not end or any(line.strip() == LINE for line in lines[:end]):
        return 0

    lines[end:end] = ["", LINE]
    msg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### `prepare-commit-msg` - prefix message with the current branch

`argv[1]` is the message file; `argv[2]` (optional) is the source (`message`,
`template`, `merge`, `squash`, `commit`). This example only prefixes messages
given with `-m` or `-F`: text added to an empty editor buffer would stop an empty
message from aborting the commit.

```toml
schema = 1
name = "branch-prefix"
version = "1.0.0"
hooks = ["prepare-commit-msg"]
priority = 100
mutating = true
continue_on_error = false
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Prefix -m / -F commit messages with '[<branch>] '."""
import subprocess
import sys
from pathlib import Path


def main() -> int:
    msg_path = Path(sys.argv[1])
    source = sys.argv[2] if len(sys.argv) > 2 else ""
    if source != "message":
        return 0

    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    if not branch or branch in ("HEAD", "main", "master"):
        return 0

    prefix = f"[{branch}] "
    text = msg_path.read_text(encoding="utf-8")
    if text.strip() and not text.startswith(prefix):
        msg_path.write_text(prefix + text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### `pre-push` - block direct pushes to `main`

`argv[1]` is remote name, `argv[2]` is remote URL; stdin receives
`<local_ref> <local_oid> <remote_ref> <remote_oid>` lines.

```toml
schema = 1
name = "protect-main-push"
version = "1.0.0"
hooks = ["pre-push"]
priority = 100
mutating = false
continue_on_error = false
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Block direct pushes to refs/heads/main."""
import sys


def main() -> int:
    for line in sys.stdin:
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "refs/heads/main":
            print("blocked: direct push to main is disabled", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### `post-commit` - print a short commit summary

No arguments; runs after the commit is created (non-blocking).

```toml
schema = 1
name = "commit-summary"
version = "1.0.0"
hooks = ["post-commit"]
priority = 100
mutating = false
continue_on_error = true
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Print the new commit's short hash and subject."""
import subprocess


def main() -> int:
    out = subprocess.run(
        ["git", "log", "-1", "--pretty=format:committed %h %s"],
        capture_output=True, text=True, check=True,
    ).stdout
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### `post-merge` - remind to reinstall dependencies if lockfiles changed

`argv[1]` is `1` for a squash merge, `0` otherwise.

```toml
schema = 1
name = "deps-changed-notice"
version = "1.0.0"
hooks = ["post-merge"]
priority = 100
mutating = false
continue_on_error = true
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Warn if dependency manifests changed in the merge."""
import subprocess

WATCH = {"pyproject.toml", "requirements.txt", "package-lock.json"}


def main() -> int:
    changed = subprocess.run(
        ["git", "diff-tree", "-r", "--name-only", "--no-commit-id", "ORIG_HEAD", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    hits = sorted(WATCH.intersection(changed))
    if hits:
        print(f"[notice] dependency files changed ({', '.join(hits)}); consider reinstalling.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### `post-checkout` - notify on branch switch if `.env.example` changed

`argv[1]` = previous HEAD, `argv[2]` = new HEAD, `argv[3]` = `1` for branch
checkout, `0` for file checkout. On `git clone` the previous HEAD is all zeros.

```toml
schema = 1
name = "env-example-notice"
version = "1.0.0"
hooks = ["post-checkout"]
priority = 100
mutating = false
continue_on_error = true
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Warn on branch checkout if .env.example changed."""
import subprocess
import sys


def main() -> int:
    if len(sys.argv) < 4 or sys.argv[3] != "1":
        return 0  # file checkout, not a branch switch
    prev_head, new_head = sys.argv[1], sys.argv[2]
    if not prev_head.strip("0"):
        return 0  # fresh clone: nothing to compare with
    changed = subprocess.run(
        ["git", "diff", "--name-only", prev_head, new_head],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    if ".env.example" in changed:
        print("[notice] .env.example changed on this branch; check your local .env.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

### `pre-rebase` - block rebasing `main`

`argv[1]` = upstream branch; `argv[2]` (optional) = branch being rebased
(defaults to current branch).

```toml
schema = 1
name = "no-rebase-main"
version = "1.0.0"
hooks = ["pre-rebase"]
priority = 100
mutating = false
continue_on_error = false
profile = "exec"
entry = "hook.py"
```

```python
#!/usr/bin/env python3
"""Block rebasing the main branch."""
import subprocess
import sys


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[2]:
        branch = sys.argv[2]
    else:
        branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    if branch == "main":
        print("blocked: rebasing main is disabled", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

## 6. Develop and test your unit

```bash
githook-forge verify ./my-unit              # manifest and profile rules
githook-forge test ./my-unit --trust        # runs each hook twice in a scratch repo
githook-forge install --trust ./my-unit
githook-forge log --unit my-unit            # what ran, and how it exited
```

`test` checks exit codes, that a second run changes nothing more, that a
non-mutating unit changes nothing, and that an empty commit message stays empty
for `commit-msg` and for `prepare-commit-msg` - the latter catches hooks that
fill the empty editor buffer and so break `git commit` aborting on an empty
message.
Put your own input in `tests/fixtures/<hook>`. To try a unit without touching your
real git config, follow the README's manual testing steps.

## 7. Publishing and trust

- Put `githook_forge.toml` at the root of a GitHub repo.
- Tag `vX.Y.Z` matching the manifest and publish a release. Users can pin `@vX.Y.Z`,
  and `githook-forge update` shows old and new versions before switching.
- Optional signature: `githook-forge sign . --key ~/.ssh/id_ed25519`, commit
  `githook_forge.sig`, and publish your public key. Users run
  `githook-forge trust you@example.com your.pub`. Sign a clean checkout: the
  signature covers every file.
- `exec` units: users review the code and install with `--trust`.

## 8. Checklist before release

- [ ] `githook-forge verify` passes
- [ ] `githook-forge test` passes
- [ ] profile is `text-transform` unless code is truly needed
- [ ] started from `init-unit --pattern` if one of the three patterns fits
- [ ] `mutating` and `continue_on_error` set deliberately
- [ ] tag, release and manifest version agree
- [ ] the unit's README says what it changes and why
