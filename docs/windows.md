# Windows Compatibility Notes

## Summary

- **WSL (Windows Subsystem for Linux):** Works out of the box. WSL provides a standard
  Linux environment, so `#!/bin/sh` trampolines, `curses`, `resource`, and
  `bwrap`/`unshare` sandboxing all work natively.
- **Native Windows (Git for Windows):** Not supported in v0.1.0, but very achievable.
  The core (`manifest`, `registry`, `transform`, `dispatcher`, `cli`, `templates`,
  `conformance`) is pure Python stdlib with no hard POSIX blockers. A small
  compatibility pass (~30-50 lines) would make `.py` and `text-transform` units work,
  minus OS-level sandboxing and stdlib `curses`.

## What Needs Attention for Native Windows

### 1. Trampoline paths (`src/githook_forge/installer.py`)
Git for Windows runs hooks through its bundled MSYS2 `sh`, so `#!/bin/sh` trampolines
do execute. However, `PYTHONPATH` and `sys.executable` written into the trampoline
need forward-slash paths (e.g., `Path.as_posix()`), because raw `C:\...` backslashes
are interpreted as escapes by `sh`.

### 2. Curses TUI (`src/githook_forge/tui.py`)
Python on Windows does not bundle `curses` in the standard library.
- Lazy-import `curses` inside `run_tui()` so the rest of the CLI still works without it.
- On Windows, users can install `windows-curses` to enable `githook-forge tui`
  (or treat it as an optional extra).

### 3. Non-`.py` `exec` units and legacy hooks (`src/githook_forge/dispatcher.py`, `legacy.py`)
- `.py` units work on Windows because the dispatcher invokes them via `sys.executable`.
- Shell scripts (e.g., `forge-entry.sh` or extensionless `#!/bin/sh` hooks in a legacy
  hooks dir) cannot be executed directly via `subprocess.run([str(entry)])` on Windows;
  they would need to be launched through `sh` (e.g., `shutil.which("sh")` from Git for
  Windows).

### 4. OS sandboxing (`src/githook_forge/sandbox.py`)
`sandbox-exec` (macOS), `bwrap`/`unshare` (Linux), and `resource.setrlimit` are
POSIX-only. `sandbox.py` already degrades cleanly by raising `SandboxUnavailable` and
lazy-importing `resource`, so `--sandbox` would simply remain unavailable on native
Windows.

### 5. Minor details
- `os.chmod(0o755)` is a harmless no-op on Windows.
- `~/.config/githook_forge` works via `Path.expanduser()`, though `%APPDATA%` is more
  idiomatic on Windows if native support becomes a priority.
- Line endings: generated `#!/bin/sh` trampolines should always be written with `\n`
  (LF), not `\r\n` (CRLF), so MSYS2 `sh` does not fail on a trailing `\r`.
