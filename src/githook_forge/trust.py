"""Pinning, review aid and signatures for units."""
import hashlib
import os
import subprocess
from pathlib import Path

from .paths import allowed_signers_file, allowlist_file

IGNORED_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv"}
IGNORED_FILES = {".DS_Store"}
SIGNATURE_NAME = "githook_forge.sig"
NAMESPACE = "githook-forge"

_SCAN = ("subprocess", "os.system", "socket", "urllib", "http://", "https://", "requests",
         "eval", "exec(", "ctypes", "curl ", "wget ", "rm -rf")


def ignored(name: str) -> bool:
    return name in IGNORED_DIRS or name in IGNORED_FILES or name.endswith(".pyc")


def unit_files(unit_dir: Path) -> list:
    found = []
    for root, dirs, files in os.walk(unit_dir):
        dirs[:] = [d for d in dirs if not ignored(d)]
        found += [Path(root) / f for f in files if not ignored(f)]
    return sorted(found, key=lambda p: os.fsencode(p.relative_to(unit_dir)))


def tree_digest(unit_dir: Path) -> str:
    """sha256 over paths, executable bits and contents (signature file excluded)."""
    h = hashlib.sha256()
    for p in unit_files(unit_dir):
        rel = p.relative_to(unit_dir)
        if str(rel) == SIGNATURE_NAME:
            continue
        data = p.read_bytes()
        mode = "x" if p.stat().st_mode & 0o111 else "-"
        h.update(os.fsencode(rel) + b"\0" + f"{mode}{len(data)}".encode() + b"\0" + data)
    return h.hexdigest()


def scan(unit_dir: Path) -> list:
    """Point a reviewer at risky-looking code. This is an aid, not a guarantee."""
    findings = []
    for p in unit_files(unit_dir):
        if p.suffix in (".md", ".txt", ".toml", ".png", ".yml") or p.stat().st_size > 512 * 1024:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        hits = [word.strip() for word in _SCAN if word in text]
        if hits:
            findings.append(f"{p.relative_to(unit_dir)}: {', '.join(hits)}")
    return findings


def allowlisted(digest: str) -> bool:
    try:
        lines = allowlist_file().read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    return any(line.split()[:1] == [digest] for line in lines)


class SignatureError(ValueError):
    pass


def _ssh_keygen(args: list, data: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run(["ssh-keygen", *args], input=data, capture_output=True)


def sign(unit_dir: Path, key: Path) -> Path:
    proc = _ssh_keygen(["-Y", "sign", "-f", str(key), "-n", NAMESPACE], tree_digest(unit_dir).encode())
    if proc.returncode != 0:
        raise SignatureError(f"signing failed: {proc.stderr.decode().strip()}")
    target = unit_dir / SIGNATURE_NAME
    target.write_bytes(proc.stdout)
    return target


def add_signer(identity: str, pubkey_file: Path) -> None:
    parts = pubkey_file.read_text(encoding="utf-8").split()
    if len(parts) < 2 or not parts[0].startswith(("ssh-", "ecdsa-", "sk-")):
        raise SignatureError(f"{pubkey_file} is not an SSH public key")
    if not identity or any(c.isspace() for c in identity):
        raise SignatureError("identity must be one word, such as an email address")
    target = allowed_signers_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(f'{identity} namespaces="{NAMESPACE}" {parts[0]} {parts[1]}\n')


def verify_signature(unit_dir: Path) -> tuple:
    """Return (status, signer): 'unsigned', 'trusted' or 'unknown-key'.
    A signature that does not match the content raises SignatureError."""
    sig = unit_dir / SIGNATURE_NAME
    if not sig.is_file():
        return "unsigned", None
    data = tree_digest(unit_dir).encode()
    check = _ssh_keygen(["-Y", "check-novalidate", "-n", NAMESPACE, "-s", str(sig)], data)
    if check.returncode != 0:
        raise SignatureError("signature does not match the unit contents")
    signers = allowed_signers_file()
    if signers.is_file():
        found = _ssh_keygen(["-Y", "find-principals", "-s", str(sig), "-f", str(signers)])
        for identity in found.stdout.decode().split():
            ok = _ssh_keygen(["-Y", "verify", "-f", str(signers), "-I", identity,
                              "-n", NAMESPACE, "-s", str(sig)], data)
            if ok.returncode == 0:
                return "trusted", identity
    return "unknown-key", None
