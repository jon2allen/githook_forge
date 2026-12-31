"""Small wrappers around the git command line."""
import subprocess
from pathlib import Path


def git(*args, input=None, check=True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], input=input, capture_output=True, check=check)


def nul_split(data: bytes) -> list:
    return [p.decode("utf-8", "surrogateescape") for p in data.split(b"\0") if p]


def config_get(key: str, *, path: bool = False) -> str:
    args = ["config", "--global"] + (["--type=path"] if path else []) + ["--get", key]
    return git(*args, check=False).stdout.decode().strip()


def config_set(key: str, value: str) -> None:
    git("config", "--global", key, value)


def config_unset(key: str) -> None:
    git("config", "--global", "--unset", key, check=False)


def rev_parse(flag: str) -> Path | None:
    proc = git("rev-parse", flag, check=False)
    out = proc.stdout.decode("utf-8", "surrogateescape").rstrip("\n")
    return Path(out).absolute() if proc.returncode == 0 and out else None
