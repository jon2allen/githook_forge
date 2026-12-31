"""Limits for exec units: scrubbed environment, timeout, CPU limit, and an
opt-in OS sandbox (no network; on macOS also no writes outside the repo/tmp)."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

_KEEP = {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "LANG", "TZ", "TMPDIR",
         "SSH_AUTH_SOCK", "XDG_CONFIG_HOME", "NO_COLOR"}
_KEEP_PREFIXES = ("LC_", "GIT_", "GITHOOK_FORGE_")


def scrub(env: dict, sandboxed: bool = False) -> dict:
    """Drop everything a hook does not need, such as API tokens."""
    out = {k: v for k, v in env.items() if k in _KEEP or k.startswith(_KEEP_PREFIXES)}
    if sandboxed:
        out.pop("SSH_AUTH_SOCK", None)
    return out


class SandboxUnavailable(OSError):
    pass


def wrap(cmd: list, writable: list) -> list:
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        paths = [os.path.realpath(str(p)) for p in writable if p]
        paths += [os.path.realpath(tempfile.gettempdir())]
        allow = " ".join(f'(subpath "{_quote(p)}")' for p in paths)
        protect = " ".join(
            f'(subpath "{_quote(os.path.join(p, "hooks"))}") (literal "{_quote(os.path.join(p, "config"))}")'
            for p in paths if Path(p, "HEAD").exists())
        profile = ("(version 1)(allow default)(deny network*)(deny file-write*)"
                   f'(allow file-write* {allow} (literal "/dev/null") (literal "/dev/tty"))')
        if protect:
            profile += f"(deny file-write* {protect})"
        return ["sandbox-exec", "-p", profile] + cmd
    if sys.platform.startswith("linux"):
        if shutil.which("bwrap"):
            # bubblewrap: read-only root, writable only where the unit may write, no network
            args = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                    "--tmpfs", "/tmp", "--unshare-net", "--die-with-parent"]
            for p in writable:
                if p:
                    rp = os.path.realpath(str(p))
                    args += ["--bind", rp, rp]
            return args + ["--"] + cmd
        if shutil.which("unshare"):
            # fallback: blocks the network only, filesystem stays writable
            return ["unshare", "--map-root-user", "--net", "--"] + cmd
    raise SandboxUnavailable("no sandbox tool on this system (need sandbox-exec, bwrap or unshare)")


def _quote(path: str) -> str:
    return path.replace("\\", "\\\\").replace('"', '\\"')


def _cpu_limit(seconds: int):
    def apply():
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
        limit = seconds if hard == resource.RLIM_INFINITY else min(seconds, hard)
        resource.setrlimit(resource.RLIMIT_CPU, (limit, hard))
    return apply


def _descendants(pid: int) -> list:
    listing = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout
    children = {}
    for line in listing.splitlines():
        child, parent = (int(x) for x in line.split())
        children.setdefault(parent, []).append(child)
    found, queue = [], [pid]
    while queue:
        for child in children.get(queue.pop(), []):
            found.append(child)
            queue.append(child)
    return found


def run(cmd: list, stdin_data: bytes | None, env: dict, timeout: int) -> tuple:
    """Run a unit. Returns (exit code, timed_out)."""
    proc = subprocess.Popen(cmd, stdin=None if stdin_data is None else subprocess.PIPE,
                            env=env, preexec_fn=_cpu_limit(timeout))
    try:
        proc.communicate(input=stdin_data, timeout=timeout)
        return proc.returncode, False
    except subprocess.TimeoutExpired:
        for pid in _descendants(proc.pid) + [proc.pid]:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.communicate()
        return 2, True
    except BaseException:
        proc.kill()
        raise
