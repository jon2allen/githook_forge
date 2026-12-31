```bash
githook-forge init-unit signature --profile exec
```

# Adding a signature to commit messages

Run the command from the directory where you want to create the unit. It creates a
`signature/` directory with an executable `commit-msg` scaffold. The command's raw
output is:

```text
wrote signature/githook_forge.toml
wrote signature/hook.py
```

The initial `hook.py` is an example that blocks messages containing `WIP`. The
following steps replace it with a hook that appends `Crafted by Jon Allen` after a
blank line. No CI workflow or test fixtures are created unless separately requested.

## 1. Update the manifest

Edit `signature/githook_forge.toml` so it matches the message-mutating behavior:

```toml
schema = 1
name = "signature"
version = "0.1.0"
profile = "exec"
hooks = ["commit-msg"]
priority = 100
mutating = true
continue_on_error = false
entry = "hook.py"
```

`mutating = true` is required because this hook edits the commit-message file.

## 2. Replace `hook.py`

Put the following in `signature/hook.py` and keep it executable:

```python
#!/usr/bin/env python3
"""Append 'Crafted by Jon Allen' to a commit message if not present."""
import sys
from pathlib import Path

LINE = "Crafted by Jon Allen"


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

    # Do nothing if the message is empty or already has the trailer.
    if not end or any(line.strip() == LINE for line in lines[:end]):
        return 0

    lines[end:end] = ["", LINE]
    msg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

For example, this message:

```text
Subject line
```

becomes:

```text
Subject line

Crafted by Jon Allen
```

The hook also:

- Avoids adding a duplicate trailer or rewriting the file on subsequent runs.
- Leaves empty messages empty so Git can still abort them.
- Inserts the trailer before Git comments and the `commit -v` scissors line.
- Returns exit status `2` with a usage message if no message file is supplied.

## 3. Validate and test

From the directory containing `signature/`, run:

```bash
githook-forge verify signature
githook-forge test signature --trust
```

Validation output:

```text
ok: signature 0.1.0 (profile=exec, hooks=commit-msg)
```

Conformance output:

```text
ok   commit-msg
ok   commit-msg, empty message
```

The conformance test runs the hook twice to check idempotence and verifies that an
empty message remains empty. Review the code before using `--trust`, because this
profile executes the unit's Python code.

## 4. Install the unit

After reviewing and testing it, install it from the same parent directory:

```bash
githook-forge install --trust ./signature
```

Once installed and enabled, subsequent commit messages will receive the blank line
and `Crafted by Jon Allen` trailer, unless that trailer is already present or the
message is empty. Other enabled units continue to run in priority order.
