"""JSON registry of installed units. States: 'enabled' | 'disabled'."""
import json
import os
import tempfile
import time
from pathlib import Path

from . import SCHEMA_VERSION
from .manifest import DEFAULT_TIMEOUT, KNOWN_HOOKS, TEXT_HOOKS, Unit, validate_transform_spec
from .paths import debug_file, diff_debug_file, fail_closed_file, registry_file, units_dir


class RegistryError(Exception):
    """The registry file exists but cannot be used."""


def _validate_record(name: str, r) -> None:
    if not isinstance(r, dict) or r.get("name") != name:
        raise ValueError(f"bad record {name!r}")
    hooks = r.get("hooks")
    if not isinstance(hooks, list) or not all(isinstance(h, str) and h in KNOWN_HOOKS for h in hooks):
        raise ValueError(f"bad hooks in {name!r}")
    if r.get("state") not in ("enabled", "disabled"):
        raise ValueError(f"bad state in {name!r}")
    if type(r.get("priority")) is not int:
        raise ValueError(f"bad priority in {name!r}")
    if not isinstance(r.get("mutating"), bool) or not isinstance(r.get("continue_on_error"), bool):
        raise ValueError(f"bad flags in {name!r}")
    if not isinstance(r.get("sha256"), str):
        raise ValueError(f"bad sha256 in {name!r}")
    profile = r.get("profile", "exec")
    if profile not in ("exec", "text-transform"):
        raise ValueError(f"bad profile in {name!r}")
    if profile == "exec" and "entry" not in r:
        raise ValueError(f"missing entry in {name!r}")
    entry = r.get("entry", "")
    if not isinstance(entry, str):
        raise ValueError(f"bad entry in {name!r}")
    if profile == "text-transform":
        if entry:
            raise ValueError(f"text-transform unit {name!r} cannot have entry")
        bad_hooks = [h for h in hooks if h not in TEXT_HOOKS]
        if bad_hooks:
            raise ValueError(f"text-transform {name!r} has unsupported hooks: {', '.join(bad_hooks)}")
        errors = validate_transform_spec(r.get("transform"))
        if errors:
            raise ValueError(f"bad transform in {name!r}: {'; '.join(errors)}")
    if "disabled_hooks" in r:
        off = r["disabled_hooks"]
        if not isinstance(off, list) or not all(isinstance(h, str) and h in KNOWN_HOOKS for h in off):
            raise ValueError(f"bad disabled_hooks in {name!r}")
    if "trusted" in r and not isinstance(r["trusted"], bool):
        raise ValueError(f"bad trusted flag in {name!r}")
    if "sandbox" in r and not isinstance(r["sandbox"], bool):
        raise ValueError(f"bad sandbox flag in {name!r}")
    if "timeout" in r and r["timeout"] is not None:
        if type(r["timeout"]) is not int or r["timeout"] <= 0:
            raise ValueError(f"bad timeout in {name!r}")


class Registry:
    def __init__(self, file: Path | None = None, units: Path | None = None):
        self.file = file or registry_file()
        self.units = units or units_dir()

    def load(self) -> dict:
        try:
            text = self.file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"schema": SCHEMA_VERSION, "units": {}}
        except (OSError, UnicodeDecodeError) as e:
            raise RegistryError(f"cannot read {self.file}: {e}") from e
        try:
            data = json.loads(text)
            if not isinstance(data, dict) or data.get("schema") != SCHEMA_VERSION:
                raise ValueError(f"unsupported schema {data.get('schema') if isinstance(data, dict) else data!r}")
            units = data["units"]
            if not isinstance(units, dict):
                raise ValueError("units must be an object")
            for name, r in units.items():
                _validate_record(name, r)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise RegistryError(f"corrupt registry {self.file}: {e!r}") from e
        return data

    def save(self, data: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.file.parent, prefix=".registry-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, self.file)

    def add(self, unit: Unit, source: str, sha256: str, **extra) -> dict:
        data = self.load()
        record = {
            "name": unit.name,
            "version": unit.version,
            "hooks": list(unit.hooks),
            "priority": unit.priority,
            "mutating": unit.mutating,
            "continue_on_error": unit.continue_on_error,
            "entry": unit.entry,
            "profile": unit.profile,
            "transform": unit.transform,
            "timeout": unit.timeout or DEFAULT_TIMEOUT,
            "source": source,
            "sha256": sha256,
            "state": "enabled",
            "trusted": True,
            "sandbox": False,
            "commit": None,
            "ref": None,
            "signer": None,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        record.update(extra)
        data["units"][unit.name] = record
        self.save(data)
        return record

    def remove(self, name: str) -> bool:
        data = self.load()
        if name not in data["units"]:
            return False
        del data["units"][name]
        self.save(data)
        return True

    def get(self, name: str) -> dict | None:
        return self.load()["units"].get(name)

    def all(self) -> list:
        return sorted(self.load()["units"].values(), key=lambda r: (r["priority"], r["name"]))

    def set_state(self, name: str, state: str, **extra) -> bool:
        if state not in ("enabled", "disabled"):
            raise ValueError(f"state must be enabled|disabled, got {state!r}")
        data = self.load()
        if name not in data["units"]:
            return False
        data["units"][name]["state"] = state
        data["units"][name].update(extra)
        self.save(data)
        return True

    def set_priority(self, name: str, priority: int) -> bool:
        """Change a unit's chain priority (lower runs first)."""
        if type(priority) is not int or priority < 0:
            raise ValueError(f"priority must be a non-negative integer, got {priority!r}")
        data = self.load()
        if name not in data["units"]:
            return False
        data["units"][name]["priority"] = priority
        self.save(data)
        return True

    def set_hook_state(self, name: str, hook: str, disabled: bool) -> bool:
        """Disable or re-enable a single hook of a unit (unit stays enabled)."""
        if hook not in KNOWN_HOOKS:
            raise ValueError(f"unknown hook {hook!r}; known: {', '.join(KNOWN_HOOKS)}")
        data = self.load()
        if name not in data["units"]:
            return False
        off = list(data["units"][name].get("disabled_hooks", []))
        if disabled and hook not in off:
            off.append(hook)
        elif not disabled and hook in off:
            off.remove(hook)
        data["units"][name]["disabled_hooks"] = off
        self.save(data)
        return True

    def active_for(self, hook: str) -> list:
        """Units serving `hook` and enabled, in chain order (priority, name)."""
        return [r for r in self.all()
                if r["state"] == "enabled" and hook in r["hooks"]
                and hook not in r.get("disabled_hooks", [])]

    def fail_closed(self) -> bool:
        return fail_closed_file().exists()

    def set_fail_closed(self, value: bool) -> None:
        marker = fail_closed_file()
        if value:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    def debug(self) -> bool:
        if os.environ.get("GITHOOK_FORGE_DEBUG", "").lower() in ("1", "true", "yes", "on"):
            return True
        return debug_file().exists()

    def set_debug(self, value: bool) -> None:
        marker = debug_file()
        if value:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    def diff_debug(self) -> bool:
        if os.environ.get("GITHOOK_FORGE_DIFF_DEBUG", "").lower() in ("1", "true", "yes", "on"):
            return True
        return diff_debug_file().exists()

    def set_diff_debug(self, value: bool) -> None:
        marker = diff_debug_file()
        if value:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        else:
            marker.unlink(missing_ok=True)

    def unit_dir(self, name: str) -> Path:
        return self.units / name
