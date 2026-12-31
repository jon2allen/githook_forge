"""Fetch a unit from a local path, github:owner/repo[@ref] or pypi:name[==version]."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .manifest import MANIFEST_NAME
from .trust import ignored

GITHUB_URL = "https://github.com"
GITHUB_API = "https://api.github.com"
PYPI_URL = "https://pypi.org/pypi"
_WORD = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9_.-]*\Z")
_REF = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9_./+-]*\Z")
_SHA = re.compile(r"\A[0-9a-f]{40}\Z")
_TAG = re.compile(r"\Av?\d+\.\d+\.\d+\Z")


@dataclass
class Source:
    kind: str                 # local | github | pypi
    path: Path | None = None
    owner: str = ""
    repo: str = ""
    ref: str | None = None
    name: str = ""
    version: str | None = None


def parse_source(source: str) -> Source:
    if source.startswith("github:"):
        rest, _, ref = source[len("github:"):].partition("@")
        owner, _, repo = rest.partition("/")
        if not _WORD.match(owner) or not _WORD.match(repo) or (ref and not _REF.match(ref)):
            raise ValueError(f"bad github source: {source!r} (want github:owner/repo[@ref])")
        return Source("github", owner=owner, repo=repo, ref=ref or None)
    if source.startswith("pypi:"):
        name, _, version = source[len("pypi:"):].partition("==")
        if not _WORD.match(name) or (version and not _REF.match(version)):
            raise ValueError(f"bad pypi source: {source!r} (want pypi:name[==version])")
        return Source("pypi", name=name, version=version or None)
    return Source("local", path=Path(source).expanduser().resolve())


def newer_source(source: str) -> str:
    """What `update` should fetch: version pins move on, branches stay."""
    s = parse_source(source)
    if s.kind == "github":
        if s.ref and _SHA.match(s.ref):
            raise ValueError(f"pinned to commit {s.ref[:12]}; install a newer one explicitly")
        keep = f"@{s.ref}" if s.ref and not _TAG.match(s.ref) else ""
        return f"github:{s.owner}/{s.repo}{keep}"
    if s.kind == "pypi":
        return f"pypi:{s.name}"
    return source


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "githook-forge"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def latest_release(owner: str, repo: str) -> str | None:
    """Tag of the latest GitHub release, or None if the repo has none."""
    url = f"{GITHUB_API}/repos/{owner}/{repo}/releases/latest"
    try:
        tag = json.loads(_get(url))["tag_name"]
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise ValueError(f"cannot find the latest release (HTTP {e.code}); pass @ref") from e
    except (urllib.error.URLError, ValueError, KeyError) as e:
        raise ValueError(f"cannot find the latest release ({e}); pass @ref") from e
    if not _REF.match(tag):
        raise ValueError(f"unusable release tag: {tag!r}")
    return tag


def _git(*args) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    # No hooks while fetching: our own post-checkout must not run on the clone.
    proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args],
                          capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def _copy(src: Path, dest: Path) -> None:
    root = src.resolve()
    for folder, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if not ignored(d)]
        for name in dirs + files:
            p = Path(folder) / name
            if p.is_symlink() and not (p.exists() and p.resolve().is_relative_to(root)):
                raise ValueError(f"symlink leads outside the unit: {p.relative_to(src)}")
    shutil.copytree(src, dest, ignore=lambda _, names: [n for n in names if ignored(n)])


def _copy_checkout(src: Path, dest: Path) -> None:
    """A local git checkout: take what git does not ignore, as a clone would."""
    listing = subprocess.run(["git", "-C", str(src), "ls-files", "-co", "--exclude-standard", "-z"],
                             capture_output=True)
    if listing.returncode != 0:
        return _copy(src, dest)
    root = src.resolve()
    dest.mkdir(parents=True)
    for raw in listing.stdout.split(b"\0"):
        rel = Path(os.fsdecode(raw))
        p = src / rel
        if not raw or any(ignored(part) for part in rel.parts) or not os.path.lexists(p):
            continue
        if p.is_symlink() and not (p.is_file() and p.resolve().is_relative_to(root)):
            raise ValueError(f"symlink leads outside the unit: {rel}")
        if p.is_file():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest / rel)


def _fetch_github(s: Source, dest: Path) -> dict:
    url = f"{GITHUB_URL}/{s.owner}/{s.repo}.git"
    ref = s.ref or latest_release(s.owner, s.repo)
    with tempfile.TemporaryDirectory(prefix="githook_forge-clone-") as tmp:
        clone = Path(tmp) / "repo"
        if ref and _SHA.match(ref):
            _git("init", "-q", str(clone))
            _git("-C", str(clone), "fetch", "-q", "--depth", "1", url, ref)
            _git("-C", str(clone), "checkout", "-q", "FETCH_HEAD")
        else:
            branch = ["--branch", ref] if ref else []
            _git("clone", "-q", "--depth", "1", *branch, url, str(clone))
        commit = _git("-C", str(clone), "rev-parse", "HEAD")
        _copy(clone, dest)
    return {"commit": commit, "ref": ref}


def _fetch_pypi(s: Source, dest: Path) -> dict:
    try:
        data = json.loads(_get(f"{PYPI_URL}/{s.name}/json"))
        version = s.version or data["info"]["version"]
        sdist = next(f for f in data["releases"][version]
                     if f["packagetype"] == "sdist" and f["filename"].endswith(".tar.gz"))
        archive = _get(sdist["url"])
        expected = sdist["digests"]["sha256"]
    except (urllib.error.URLError, KeyError, StopIteration, ValueError) as e:
        raise ValueError(f"no usable source release for pypi:{s.name} ({e!r})") from e
    if hashlib.sha256(archive).hexdigest() != expected:
        raise ValueError("download does not match the sha256 published by PyPI")
    if not hasattr(tarfile, "data_filter"):
        raise ValueError("this Python cannot extract archives safely; upgrade to 3.11.4 or later")
    with tempfile.TemporaryDirectory(prefix="githook_forge-sdist-") as tmp:
        path = Path(tmp) / "sdist.tar.gz"
        path.write_bytes(archive)
        out = Path(tmp) / "out"
        with tarfile.open(path) as tar:
            tar.extractall(out, filter="data")
        roots = [p.parent for p in [*out.glob(MANIFEST_NAME), *out.glob(f"*/{MANIFEST_NAME}")]]
        if not roots:
            raise ValueError(f"pypi:{s.name} {version} ships no {MANIFEST_NAME}")
        _copy(roots[0], dest)
    return {"commit": None, "ref": version}


def fetch(source: str, dest: Path) -> dict:
    """Copy the unit into `dest`. Returns {'commit', 'ref'}."""
    s = parse_source(source)
    if s.kind == "github":
        return _fetch_github(s, dest)
    if s.kind == "pypi":
        return _fetch_pypi(s, dest)
    if not s.path.is_dir():
        raise ValueError(f"not a directory: {s.path}")
    commit = None
    if (s.path / ".git").exists():
        try:
            commit = _git("-C", str(s.path), "rev-parse", "HEAD")
        except ValueError:
            pass    # a repo with no commits yet
        _copy_checkout(s.path, dest)
    else:
        _copy(s.path, dest)
    return {"commit": commit, "ref": None}
