"""Filesystem layout, overridable via environment for tests."""
import os
from pathlib import Path


def githook_forge_home() -> Path:
    """Registry/units/logs root. GITHOOK_FORGE_HOME overrides the default."""
    return Path(os.environ.get("GITHOOK_FORGE_HOME") or "~/.config/githook_forge").expanduser().absolute()


def hooks_dir() -> Path:
    """The forge's own core.hooksPath target. It is never shared with the
    standalone hooks in ~/.git_hooks. GITHOOK_FORGE_DIR overrides it."""
    override = os.environ.get("GITHOOK_FORGE_DIR")
    return Path(override).expanduser().absolute() if override else githook_forge_home() / "hooks"


def registry_file() -> Path:
    return githook_forge_home() / "registry.json"


def units_dir() -> Path:
    return githook_forge_home() / "units"


def log_file() -> Path:
    return githook_forge_home() / "logs" / "hooks.jsonl"


def fail_closed_file() -> Path:
    """Fail mode lives outside the registry, so a corrupt registry cannot hide it."""
    return githook_forge_home() / "fail_closed"


def debug_file() -> Path:
    """Debug flag lives outside the registry, same reason as fail_closed."""
    return githook_forge_home() / "debug"


def diff_debug_file() -> Path:
    """Diff-debug flag, same storage pattern as fail_closed."""
    return githook_forge_home() / "diff_debug"


def allowed_signers_file() -> Path:
    return githook_forge_home() / "trust" / "allowed_signers"


def allowlist_file() -> Path:
    """Optional list of sha256 digests of reviewed units, one per line."""
    return githook_forge_home() / "allowlist"
