import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from githook_forge import dispatcher, installer
from githook_forge.cli import main as cli_main
from githook_forge.execlog import read_log
from githook_forge.manifest import load_and_validate, validate, load_manifest, Unit
from githook_forge.registry import Registry
from githook_forge.trust import tree_digest


@pytest.fixture
def home(tmp_path, monkeypatch):
    # never let a test touch the real hooks dir, forge home or global git config
    monkeypatch.setenv("GITHOOK_FORGE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GITHOOK_FORGE_DIR", str(tmp_path / "hooks"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GITHOOK_FORGE_CHAIN",
                 "GIT_LOCAL_HOOK_RAN", "GIT_LOCAL_COMMIT_MSG_RAN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def make_unit(dir_path: Path, name="u1", hooks=("commit-msg",), priority=100,
              script="#!/bin/sh\nexit 0\n", mutating=False, continue_on_error=False,
              version="1.0.0"):
    dir_path.mkdir(parents=True, exist_ok=True)
    (dir_path / "githook_forge.toml").write_text(
        f'schema = 1\nname = "{name}"\nversion = "{version}"\n'
        f'hooks = [{", ".join(repr(h) for h in hooks)}]\n'
        f"priority = {priority}\nmutating = {str(mutating).lower()}\n"
        f"continue_on_error = {str(continue_on_error).lower()}\nentry = \"hook.sh\"\n",
        encoding="utf-8")
    entry = dir_path / "hook.sh"
    entry.write_text(script, encoding="utf-8")
    entry.chmod(entry.stat().st_mode | stat.S_IXUSR)
    return dir_path


# --- manifest ---

def test_manifest_valid(tmp_path):
    d = make_unit(tmp_path / "u")
    unit = load_and_validate(d)
    assert unit.name == "u1"
    assert unit.hooks == ["commit-msg"]
    assert validate(unit, d) == []


def test_manifest_rejects_unknown_hook_and_missing_entry(tmp_path):
    d = tmp_path / "u"
    d.mkdir()
    (d / "githook_forge.toml").write_text(
        'name = "bad"\nversion = "1.0.0"\nhooks = ["nope"]\nentry = "missing.sh"\n')
    unit = load_manifest(d)
    errors = validate(unit, d)
    assert any("unknown hook" in e for e in errors)
    assert any("entry not found" in e for e in errors)


# --- registry ---

def test_registry_crud_and_order(home):
    reg = Registry()
    from githook_forge.manifest import Unit
    reg.add(Unit(name="b", version="1.0.0", hooks=["pre-commit"], priority=50), "local:/x", "h1")
    reg.add(Unit(name="a", version="1.0.0", hooks=["pre-commit"], priority=50), "local:/y", "h2")
    reg.add(Unit(name="c", version="1.0.0", hooks=["commit-msg"], priority=10), "local:/z", "h3")
    names = [u["name"] for u in reg.active_for("pre-commit")]
    assert names == ["a", "b"]  # priority tie -> name order
    reg.set_state("a", "disabled")
    assert [u["name"] for u in reg.active_for("pre-commit")] == ["b"]
    assert reg.remove("b") is True
    assert reg.remove("b") is False


def test_set_hook_state_disables_single_hook(home):
    reg = Registry()
    reg.add(Unit(name="u", version="1.0.0",
                 hooks=["pre-commit", "commit-msg", "pre-merge-commit"], priority=100),
            "local:/x", "h1")
    assert [r["name"] for r in reg.active_for("pre-merge-commit")] == ["u"]
    assert reg.set_hook_state("u", "pre-merge-commit", disabled=True) is True
    # only that hook is off; the unit stays enabled for the others
    assert reg.active_for("pre-merge-commit") == []
    assert [r["name"] for r in reg.active_for("pre-commit")] == ["u"]
    assert reg.get("u")["state"] == "enabled"
    assert reg.get("u")["disabled_hooks"] == ["pre-merge-commit"]
    assert reg.set_hook_state("u", "pre-merge-commit", disabled=False) is True
    assert [r["name"] for r in reg.active_for("pre-merge-commit")] == ["u"]
    assert reg.get("u")["disabled_hooks"] == []
    assert reg.set_hook_state("nope", "pre-commit", True) is False
    with pytest.raises(ValueError):
        reg.set_hook_state("u", "not-a-hook", True)


def test_cli_set_hook_disable_enable(home, capsys):
    _register(home, make_unit(home / "u1", name="first",
                              hooks=("pre-commit", "commit-msg")), "first")
    assert cli_main(["set", "first", "hook=pre-commit", "disable"]) == 0
    out = capsys.readouterr().out
    assert "hook pre-commit disabled" in out
    reg = Registry()
    assert reg.active_for("pre-commit") == []
    assert [r["name"] for r in reg.active_for("commit-msg")] == ["first"]
    assert cli_main(["set", "first", "hook=pre-commit", "enable"]) == 0
    assert [r["name"] for r in reg.active_for("pre-commit")] == ["first"]
    assert cli_main(["set", "first", "hook=bogus", "disable"]) == 1
    assert cli_main(["set", "first", "hook=pre-commit", "bogus"]) == 1
    assert cli_main(["set", "ghost", "hook=pre-commit", "disable"]) == 1


# --- dispatcher ---

def _register(home, dir_path, name, **kw):
    reg = Registry()
    unit = load_and_validate(dir_path)
    reg.units.mkdir(parents=True, exist_ok=True)
    import shutil
    shutil.copytree(dir_path, reg.unit_dir(name))
    return reg.add(unit, str(dir_path), tree_digest(reg.unit_dir(name)))


def test_dispatch_order_and_exit_codes(home, monkeypatch):
    calls = home / "calls.txt"
    s1 = f'#!/bin/sh\necho one >> "{calls}"\nexit 0\n'
    s2 = f'#!/bin/sh\necho two >> "{calls}"\nexit 0\n'
    _register(home, make_unit(home / "u1", name="first", priority=10, script=s1, hooks=("commit-msg",)), "first")
    _register(home, make_unit(home / "u2", name="second", priority=20, script=s2, hooks=("commit-msg",)), "second")
    monkeypatch.delenv("GITHOOK_FORGE_CHAIN", raising=False)
    rc = dispatcher.dispatch("commit-msg", ["msgfile"], Registry())
    assert rc == 0
    assert calls.read_text().splitlines() == ["one", "two"]
    events = [e for e in read_log() if e.get("event") == "unit"]
    assert [e["unit"] for e in events] == ["first", "second"]


def test_dispatch_debug_lines_only_when_debug_on(home, monkeypatch, capsys):
    _register(home, make_unit(home / "u1", name="first", priority=10, hooks=("commit-msg",)), "first")
    monkeypatch.delenv("GITHOOK_FORGE_CHAIN", raising=False)
    monkeypatch.delenv("GITHOOK_FORGE_DEBUG", raising=False)
    assert dispatcher.dispatch("commit-msg", ["msgfile"], Registry()) == 0
    err = capsys.readouterr().err
    assert "debug:" not in err                      # off by default
    monkeypatch.setenv("GITHOOK_FORGE_DEBUG", "1")
    assert dispatcher.dispatch("commit-msg", ["msgfile"], Registry()) == 0
    err = capsys.readouterr().err
    assert "debug: dispatch commit-msg" in err
    assert "debug: unit first: start commit-msg" in err
    assert "debug: unit first: finish commit-msg (exit 0," in err


def test_dispatch_skips_individually_disabled_hook(home, monkeypatch):
    calls = home / "calls.txt"
    _register(home, make_unit(home / "u1", name="first", priority=10,
                             script=f'#!/bin/sh\necho ran >> "{calls}"\nexit 0\n',
                             hooks=("pre-commit", "commit-msg")), "first")
    reg = Registry()
    reg.set_hook_state("first", "commit-msg", disabled=True)
    repo = home / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    monkeypatch.chdir(repo)          # pre-commit reads the staged file list
    monkeypatch.delenv("GITHOOK_FORGE_CHAIN", raising=False)
    assert dispatcher.dispatch("commit-msg", [], reg) == 0
    assert not calls.exists()                      # hook off: unit did not run
    assert dispatcher.dispatch("pre-commit", [], reg) == 0
    assert calls.read_text().splitlines() == ["ran"]  # other hook still runs


def test_dispatch_aborts_on_failure_unless_continue_on_error(home, monkeypatch):
    calls = home / "calls.txt"
    _register(home, make_unit(home / "u1", name="bad", priority=10, hooks=("commit-msg",),
                             script=f'#!/bin/sh\necho bad >> "{calls}"\nexit 1\n'), "bad")
    _register(home, make_unit(home / "u2", name="after", priority=20, hooks=("commit-msg",),
                             script=f'#!/bin/sh\necho after >> "{calls}"\nexit 0\n'), "after")
    monkeypatch.delenv("GITHOOK_FORGE_CHAIN", raising=False)
    assert dispatcher.dispatch("commit-msg", [], Registry()) == 1
    assert calls.read_text().splitlines() == ["bad"]  # chain aborted

    # with continue_on_error the chain proceeds
    calls.unlink()
    reg = Registry()
    import shutil
    shutil.rmtree(reg.unit_dir("bad"))
    _register(home, make_unit(home / "u3", name="bad", priority=10, hooks=("commit-msg",),
                             script=f'#!/bin/sh\necho bad >> "{calls}"\nexit 1\n',
                             continue_on_error=True), "bad")
    reg = Registry()
    assert dispatcher.dispatch("commit-msg", [], reg) == 0
    assert calls.read_text().splitlines() == ["bad", "after"]


def test_dispatch_loop_guard(home, monkeypatch):
    _register(home, make_unit(home / "u1", name="loopy", hooks=("commit-msg",)), "loopy")
    monkeypatch.setenv("GITHOOK_FORGE_CHAIN", "commit-msg")
    assert dispatcher.dispatch("commit-msg", [], Registry()) == 0


def test_pre_commit_protocol_and_mutating_restage(home, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "f.txt").write_text("hello\n")
    subprocess.run(["git", "add", "f.txt"], cwd=repo, check=True)
    # unit rewrites the staged file and exits 0
    script = (
        "#!/bin/sh\n"
        "tr '\\000' '\\n' | while IFS= read -r f; do [ -n \"$f\" ] && printf 'fixed\\n' > \"$f\"; done\n"
        "exit 0\n"
    )
    _register(home, make_unit(home / "u1", name="fixer", hooks=("pre-commit",), script=script,
                             mutating=True), "fixer")
    monkeypatch.delenv("GITHOOK_FORGE_CHAIN", raising=False)
    rc = dispatcher.dispatch("pre-commit", [], Registry())
    assert rc == 0
    committed = subprocess.run(["git", "show", ":f.txt"], cwd=repo, capture_output=True).stdout
    assert committed == b"fixed\n"  # mutating fix was re-staged


# --- installer / cli ---

def test_install_local_and_uninstall(home):
    src = make_unit(home / "src" / "myunit", name="myunit", hooks=("pre-commit", "commit-msg"))
    record = installer.install(str(src), trust=True)
    assert record["name"] == "myunit"
    assert record["state"] == "enabled"
    assert len(record["sha256"]) == 64
    assert (Registry().unit_dir("myunit") / "githook_forge.toml").is_file()
    # trampolines written and hooksPath configured
    assert (Path(os.environ["GITHOOK_FORGE_DIR"]) / "pre-commit").is_file()
    hp = subprocess.run(["git", "config", "--global", "core.hooksPath"],
                        capture_output=True, text=True).stdout.strip()
    assert hp == os.environ["GITHOOK_FORGE_DIR"]
    assert installer.uninstall("myunit") is True
    assert Registry().get("myunit") is None
    assert not (Registry().unit_dir("myunit")).exists()


def test_cli_list_enable_disable(home, capsys):
    src = make_unit(home / "src" / "demo", name="demo", hooks=("commit-msg",))
    assert cli_main(["install", "--trust", str(src)]) == 0
    capsys.readouterr()
    assert cli_main(["list"]) == 0
    out = capsys.readouterr().out
    assert "demo" in out and "enabled" in out
    assert cli_main(["disable", "demo"]) == 0
    capsys.readouterr()
    assert cli_main(["list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["state"] == "disabled"
    assert cli_main(["enable", "demo"]) == 0
    capsys.readouterr()
    assert cli_main(["uninstall", "demo"]) == 0
    capsys.readouterr()
    assert cli_main(["list"]) == 0
    assert "no units" in capsys.readouterr().out


def test_set_priority_changes_chain_order(home):
    from githook_forge.manifest import Unit
    reg = Registry()
    reg.add(Unit(name="a", version="1.0.0", hooks=["pre-commit"], priority=100), "local:/a", "h")
    reg.add(Unit(name="b", version="1.0.0", hooks=["pre-commit"], priority=50), "local:/b", "h")
    assert [u["name"] for u in reg.all()] == ["b", "a"]
    assert reg.set_priority("a", 10) is True
    assert [u["name"] for u in reg.all()] == ["a", "b"]
    assert reg.set_priority("missing", 5) is False
    try:
        reg.set_priority("a", -1)
        assert False, "negative priority accepted"
    except ValueError:
        pass
