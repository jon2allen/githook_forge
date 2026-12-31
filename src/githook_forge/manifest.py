"""Unit manifest (githook_forge.toml, schema v1) loading and validation."""
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import SCHEMA_VERSION

KNOWN_HOOKS = (
    "pre-commit",
    "pre-merge-commit",
    "commit-msg",
    "prepare-commit-msg",
    "pre-push",
    "post-commit",
    "post-merge",
    "post-checkout",
    "pre-rebase",
)
STAGED_HOOKS = ("pre-commit", "pre-merge-commit")   # get the staged path list
TEXT_HOOKS = STAGED_HOOKS + ("commit-msg",)         # where text-transform applies
PROFILES = ("exec", "text-transform")
TRANSFORM_MODES = ("strip", "space", "map")

MANIFEST_NAME = "githook_forge.toml"
DEFAULT_TIMEOUT = 300
DEFAULT_MAX_INPUT = 1024 * 1024
MAX_INPUT_LIMIT = 16 * 1024 * 1024

_NAME_RE = re.compile(r"\A[a-z0-9][a-z0-9._-]*\Z")
_VERSION_RE = re.compile(r"\A\d+\.\d+\.\d+\Z")


@dataclass
class Unit:
    name: str
    version: str
    hooks: list = field(default_factory=list)
    priority: int = 100
    mutating: bool = False
    continue_on_error: bool = False
    entry: str = ""
    schema: int = SCHEMA_VERSION
    profile: str = "exec"
    transform: dict | None = None
    timeout: int = DEFAULT_TIMEOUT

    def sort_key(self):
        """Chaining convention: deterministic order by (priority, name)."""
        return (self.priority, self.name)


def validate(unit: Unit, unit_dir: Path) -> list:
    """Return a list of validation errors (empty = valid)."""
    errors = []
    if unit.schema != SCHEMA_VERSION:
        errors.append(f"schema must be {SCHEMA_VERSION}, got {unit.schema}")
    if not _NAME_RE.match(unit.name):
        errors.append(f"invalid name: {unit.name!r}")
    if not _VERSION_RE.match(unit.version):
        errors.append(f"invalid version: {unit.version!r} (want X.Y.Z)")
    if not unit.hooks:
        errors.append("hooks list is empty")
    for h in unit.hooks:
        if h not in KNOWN_HOOKS:
            errors.append(f"unknown hook type: {h!r} (known: {', '.join(KNOWN_HOOKS)})")
    if len(set(unit.hooks)) != len(unit.hooks):
        errors.append("hooks list has duplicates")
    if not 1 <= unit.timeout <= 3600:
        errors.append("timeout must be between 1 and 3600 seconds")
    if unit.profile not in PROFILES:
        errors.append(f"profile must be one of {', '.join(PROFILES)}")
    elif unit.profile == "exec":
        errors.extend(_validate_exec(unit, unit_dir))
    else:
        errors.extend(_validate_transform(unit))
    return errors


def _validate_exec(unit: Unit, unit_dir: Path) -> list:
    if unit.transform is not None:
        return ["[transform] is only allowed with profile = \"text-transform\""]
    if not unit.entry:
        return ["entry is required"]
    path = unit_dir / unit.entry
    root = unit_dir.resolve()
    if Path(unit.entry).is_absolute() or not path.resolve().is_relative_to(root):
        return [f"entry must be a file inside the unit dir: {unit.entry}"]
    if not path.is_file():
        return [f"entry not found in unit dir: {unit.entry}"]
    if not unit.entry.endswith(".py") and not os.access(path, os.X_OK):
        return [f"entry is not executable: {unit.entry}"]
    return []


def validate_transform_spec(spec) -> list:
    """Validate a [transform] dict. Returns a list of error strings."""
    errors = []
    if not isinstance(spec, dict):
        return ["[transform] block is required for text-transform"]
    unknown = set(spec) - {"mode", "strip_ranges", "replace_map", "max_input_bytes"}
    if unknown:
        errors.append(f"unknown [transform] keys: {', '.join(sorted(unknown))}")
    mode = spec.get("mode")
    if mode not in TRANSFORM_MODES:
        errors.append(f"transform.mode must be one of {', '.join(TRANSFORM_MODES)}")
    ranges = spec.get("strip_ranges", [])
    if not (isinstance(ranges, list) and all(
            isinstance(r, list) and len(r) == 2 and all(type(x) is int for x in r)
            and 0 <= r[0] <= r[1] <= 0x10FFFF for r in ranges)):
        return errors + ["transform.strip_ranges must be a list of [first, last] codepoints"]
    mapping = spec.get("replace_map", {})
    if not (isinstance(mapping, dict) and all(k and isinstance(v, str) for k, v in mapping.items())):
        return errors + ["transform.replace_map must map non-empty strings to strings"]
    if not ranges and not (mode == "map" and mapping):
        errors.append("transform matches nothing: give strip_ranges (or replace_map in map mode)")

    def stripped(text):
        return any(a <= ord(c) <= b for c in text for a, b in ranges)

    if mode == "space" and stripped(" "):
        errors.append("space mode cannot strip the space character itself")
    if mode == "map":
        for value in mapping.values():
            if stripped(value) or any(k in value for k in mapping):
                errors.append(f"replace_map value {value!r} would be transformed again")
    size = spec.get("max_input_bytes", DEFAULT_MAX_INPUT)
    if type(size) is not int or not 0 < size <= MAX_INPUT_LIMIT:
        errors.append(f"transform.max_input_bytes must be 1..{MAX_INPUT_LIMIT}")
    return errors


def _validate_transform(unit: Unit) -> list:
    errors = []
    if unit.entry:
        errors.append("text-transform units ship no code: entry is not allowed")
    bad_hooks = [h for h in unit.hooks if h not in TEXT_HOOKS]
    if bad_hooks:
        errors.append(f"text-transform only supports {', '.join(TEXT_HOOKS)}; not {', '.join(bad_hooks)}")
    return errors + validate_transform_spec(unit.transform)


def load_manifest(unit_dir: Path) -> Unit:
    """Parse githook_forge.toml from a unit directory. Raises ValueError on bad input."""
    manifest = unit_dir / MANIFEST_NAME
    if not manifest.is_file():
        raise ValueError(f"no {MANIFEST_NAME} in {unit_dir}")
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"invalid TOML in {manifest}: {e}") from e

    def get(key, kind, default=None):
        if key not in data:
            if default is None:
                raise ValueError(f"{manifest}: missing field {key!r}")
            return default
        if type(data[key]) is not kind:
            raise ValueError(f"{manifest}: {key!r} must be {kind.__name__}")
        return data[key]

    hooks = get("hooks", list, [])
    if not all(isinstance(h, str) for h in hooks):
        raise ValueError(f"{manifest}: hooks must be a list of strings")
    return Unit(
        name=get("name", str),
        version=get("version", str),
        hooks=hooks,
        priority=get("priority", int, 100),
        mutating=get("mutating", bool, False),
        continue_on_error=get("continue_on_error", bool, False),
        entry=get("entry", str, ""),
        schema=get("schema", int, SCHEMA_VERSION),
        profile=get("profile", str, "exec"),
        transform=data.get("transform"),
        timeout=get("timeout", int, DEFAULT_TIMEOUT),
    )


def load_and_validate(unit_dir: Path) -> Unit:
    unit = load_manifest(unit_dir)
    errors = validate(unit, unit_dir)
    if errors:
        raise ValueError("; ".join(errors))
    return unit
