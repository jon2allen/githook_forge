"""JSON registry of installed units. States: 'enabled' | 'disabled'."""
import json
import os
import tempfile
import time
from pathlib import Path

from . import SCHEMA_VERSION
from .manifest import DEFAULT_TIMEOUT, KNOWN_HOOKS, Unit
from .paths import debug_file, diff_debug_file, fail_closed_file, registry_file, units_dir


class RegistryError(Exception):
    """The registry file exists but cannot be used."""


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
            if data.get("schema") != SCHEMA_VERSION:
                raise ValueError(f"unsupported schema {data.get('schema')!r}")
            for name, r in data["units"].items():
                if r["name"] != name or not isinstance(r["hooks"], list):
                    raise ValueError(f"bad record {name!r}")
                int(r["priority"])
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
