"""Coexistence, safety, profiles and sources. Every test uses the isolated `home`."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from githook_forge import conformance, dispatcher, installer, legacy, sandbox, sources, trust
from githook_forge.cli import main as cli_main
from githook_forge.execlog import parse_since, read_log, redact
from githook_forge.manifest import load_and_validate
from githook_forge.paths import githook_forge_home, hooks_dir
from githook_forge.registry import Registry
from githook_forge.transform import Transform
from test_githook_forge import home, make_unit  # noqa: F401  (fixture)

EMOJI = "\U0001F600"


def git(*args, cwd=None, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def recorder(path: Path, log: Path, word: str, extra: str = "") -> Path:
    return script(path, f'echo {word} >> "{log}"\n{extra}')


@pytest.fixture
def repo(home, monkeypatch):
    git("config", "--global", "user.name", "t")
    git("config", "--global", "user.email", "t@example.com")
    git("config", "--global", "init.defaultBranch", "main")
    path = home / "repo"
    git("init", "-q", str(path))
    monkeypatch.chdir(path)
    git("commit", "-q", "--allow-empty", "-m", "initial")
    return path


def stage(repo: Path, name: str, text: str):
    (repo / name).write_text(text, encoding="utf-8")
    git("add", name)


def transform_unit(folder: Path, name="noemoji", mutating=True, extra=""):
    folder.mkdir(parents=True)
    (folder / "githook_forge.toml").write_text(
        f'schema = 1\nname = "{name}"\nversion = "1.0.0"\nprofile = "text-transform"\n'
        f'hooks = ["pre-commit", "pre-merge-commit", "commit-msg"]\nmutating = {str(mutating).lower()}\n{extra}'
        '[transform]\nmode = "strip"\nstrip_ranges = [[0x1F300, 0x1FAFF]]\n', encoding="utf-8")
    return folder


# --- hooks folder and core.hooksPath ---

def test_default_hooks_dir_is_not_the_solo_one(home, monkeypatch):
    monkeypatch.delenv("GITHOOK_FORGE_DIR")
    assert hooks_dir() == githook_forge_home() / "hooks"
    assert hooks_dir() != Path("~/.git_hooks").expanduser()


def test_setup_refuses_foreign_hooks(home, monkeypatch):
    solo = home / "solo"
    original = script(solo / "pre-commit", "exit 0\n").read_text()
    monkeypatch.setenv("GITHOOK_FORGE_DIR", str(solo))
    with pytest.raises(installer.InstallError):
        installer.setup()
    assert (solo / "pre-commit").read_text() == original
    assert not (solo / "commit-msg").exists()


def test_setup_saves_and_restore_returns_previous(home):
    git("config", "--global", "core.hooksPath", "/old/hooks")
    git("config", "--global", "core.hooksPathBackup", "/belongs/to/setup-sh")
    assert installer.setup() == "/old/hooks"
    assert installer.setup() is None    # repeating keeps the saved value
    assert git("config", "--global", "githookforge.hooksPathBackup").stdout.strip() == "/old/hooks"
    assert installer.restore() == "/old/hooks"
    assert git("config", "--global", "core.hooksPath").stdout.strip() == "/old/hooks"
    assert git("config", "--global", "core.hooksPathBackup").stdout.strip() == "/belongs/to/setup-sh"
    with pytest.raises(installer.InstallError):
        installer.restore()


# --- chain order ---

def test_commit_runs_local_then_previous_then_units(repo, home):
    log = home / "order"
    recorder(repo / ".git" / "hooks" / "pre-commit", log, "local")
    recorder(home / "old" / "pre-commit", log, "previous")
    git("config", "--global", "core.hooksPath", str(home / "old"))
    unit = make_unit(home / "u", name="u", hooks=("pre-commit",),
                     script=f'#!/bin/sh\necho "unit $GIT_LOCAL_HOOK_RAN" >> "{log}"\n')
    installer.install(str(unit), trust=True)
    stage(repo, "f", "x\n")
    git("commit", "-qm", "c")
    assert log.read_text().split("\n")[:-1] == ["local", "previous", "unit 1"]


def test_failing_previous_hook_stops_units(repo, home):
    log = home / "order"
    recorder(home / "old" / "pre-commit", log, "previous", "exit 7\n")
    git("config", "--global", "core.hooksPath", str(home / "old"))
    installer.install(str(make_unit(home / "u", name="u", hooks=("pre-commit",),
                                    script=f'#!/bin/sh\necho unit >> "{log}"\n')), trust=True)
    stage(repo, "f", "x\n")
    assert git("commit", "-qm", "c", check=False).returncode != 0
    assert log.read_text().split() == ["previous"]


def _cleaner(path: Path, project: str):
    return script(path, f"# Portable Git pre-commit hook (test)\npython3 detect_{project}.py --fix\n")


@pytest.mark.parametrize("installed, expected", [
    (set(), ["pre-commit"]),
    ({"emoji"}, ["pre-commit-emdash"]),                    # emdash still calls -legacy itself
    ({"emdash"}, ["pre-commit"]),                          # documented limitation
    ({"emoji", "emdash"}, ["pre-commit-legacy", "pre-commit-legacy.1"]),
])
def test_previous_stage_skips_only_replaced_cleaners(home, installed, expected):
    folder = home / "solo"
    _cleaner(folder / "pre-commit", "emoji")
    _cleaner(folder / "pre-commit-emdash", "emdash")
    script(folder / "pre-commit-legacy", "exit 0\n")
    script(folder / "pre-commit-legacy.1", "exit 0\n")
    script(folder / "pre-commit-legacy.disabled", "exit 0\n")
    assert [p.name for p in legacy.legacy_hooks(folder, "pre-commit", installed)] == expected


def test_unreviewed_unit_does_not_switch_off_the_solo_cleaner(repo, home):
    log = home / "order"
    script(home / "solo" / "pre-commit",
           f'# Portable Git pre-commit hook (test)\necho solo >> "{log}"\n: detect_emoji.py --fix\n')
    git("config", "--global", "core.hooksPath", str(home / "solo"))
    installer.install(str(make_unit(home / "u", name="emoji", hooks=("pre-commit",))), no_exec=True)
    assert dispatcher.dispatch("pre-commit", []) == 0
    assert log.read_text().split() == ["solo"]
    installer.enable("emoji", trust=True)
    assert dispatcher.dispatch("pre-commit", []) == 0
    assert log.read_text().split() == ["solo"]    # now replaced by the unit


def test_pre_push_input_reaches_every_script(repo, home):
    log = home / "seen"
    body = f'cat >> "{log}"\n'
    script(repo / ".git" / "hooks" / "pre-push", body)
    for name in ("a", "b"):
        installer.install(str(make_unit(home / name, name=name, hooks=("pre-push",),
                                        script="#!/bin/sh\n" + body)), trust=True)
    git("init", "-q", "--bare", str(home / "remote.git"))
    git("push", "-q", str(home / "remote.git"), "main")
    assert log.read_text().count("refs/heads/main") == 6    # 2 refs per line, 3 scripts


# --- failure modes ---

def test_corrupt_registry_fails_open_but_keeps_local_hooks(repo, home):
    log = home / "order"
    recorder(repo / ".git" / "hooks" / "pre-commit", log, "local")
    Registry().file.parent.mkdir(parents=True, exist_ok=True)
    Registry().file.write_text("{not json")
    assert dispatcher.dispatch("pre-commit", []) == 0
    assert log.read_text().split() == ["local"]
    assert cli_main(["config", "fail-closed", "on"]) == 0
    assert dispatcher.dispatch("pre-commit", []) == 2


def test_changed_unit_is_not_run(repo, home):
    installer.install(str(make_unit(home / "u", name="u", hooks=("pre-commit",))), trust=True)
    with (Registry().unit_dir("u") / "hook.sh").open("a") as fh:
        fh.write(f'touch "{home}/ran"\n')
    assert dispatcher.dispatch("pre-commit", []) == 2
    assert not (home / "ran").exists()
    assert cli_main(["doctor"]) == 1


def test_units_run_when_only_deletions_are_staged(repo, home):
    stage(repo, "f", "x\n")
    git("commit", "-qm", "add")
    installer.install(str(make_unit(home / "u", name="u", hooks=("pre-commit",),
                                    script="#!/bin/sh\nexit 1\n")), trust=True)
    git("rm", "-q", "f")
    assert git("commit", "-qm", "del", check=False).returncode != 0


# --- mutating units ---

FIXER = "#!/bin/sh\ntr '\\000' '\\n' | while IFS= read -r f; do [ -n \"$f\" ] && echo fixed > \"$f\"; done\n"


def _fixer(home):
    installer.install(str(make_unit(home / "u", name="fixer", hooks=("pre-commit",),
                                    script=FIXER, mutating=True)), trust=True)


def test_unstaged_edits_are_never_committed(repo, home):
    _fixer(home)
    stage(repo, "f", "staged\n")
    (repo / "f").write_text("staged\nnot staged\n")
    assert dispatcher.dispatch("pre-commit", []) == 1
    assert (repo / "f").read_text() == "staged\nnot staged\n"
    assert git("show", ":f").stdout == "staged\n"


def test_partial_commit_is_not_rewritten(repo, home):
    stage(repo, "f", "one\n")
    git("commit", "-qm", "add")
    _fixer(home)
    (repo / "f").write_text("two\n")
    assert git("commit", "-qm", "partial", "f", check=False).returncode != 0
    assert (repo / "f").read_text() == "two\n"


# --- text-transform ---

def test_transform_modes():
    ranges = [[0x1F300, 0x1FAFF]]
    text = f"a {EMOJI}{EMOJI} b"
    assert Transform({"mode": "strip", "strip_ranges": ranges}).apply(text) == "a  b"
    assert Transform({"mode": "space", "strip_ranges": ranges}).apply(text) == "a   b"
    mapping = Transform({"mode": "map", "strip_ranges": ranges, "replace_map": {EMOJI: ":)", "ab": "c"}})
    assert mapping.apply(text) == "a :):) b"
    assert mapping.apply(f"a{chr(0x1F389)}b") == "c"    # joined fragments stay idempotent


def test_transform_cleans_commit_and_message(repo, home):
    installer.install(str(transform_unit(home / "u")))    # no --trust: it ships no code
    stage(repo, "f", f"hi {EMOJI}\n")
    git("commit", "-qm", f"subject {EMOJI}done")
    assert git("show", "HEAD:f").stdout == "hi \n"
    assert git("log", "-1", "--format=%s").stdout == "subject done\n"


def test_diff_debug_shows_changed_lines_inline_and_logs_full_diff(repo, home, monkeypatch, capsys):
    installer.install(str(transform_unit(home / "u")))
    monkeypatch.delenv("GITHOOK_FORGE_DIFF_DEBUG", raising=False)
    msg = repo / "msg.txt"
    msg.write_text(f"subject {EMOJI}done\n")
    assert dispatcher.dispatch("commit-msg", [str(msg)]) == 0
    assert "diff:" not in capsys.readouterr().err          # off by default
    assert msg.read_text() == "subject done\n"

    monkeypatch.setenv("GITHOOK_FORGE_DIFF_DEBUG", "1")
    msg.write_text(f"subject {EMOJI}done\n")
    assert dispatcher.dispatch("commit-msg", [str(msg)]) == 0
    err = capsys.readouterr().err
    assert "[githook-forge] diff: noemoji commit-msg" in err
    assert "1 line(s) changed" in err
    assert f"L1 - subject {EMOJI}done" in err
    assert "+ subject done" in err
    diffs = [e for e in read_log() if e.get("event") == "diff"]
    assert len(diffs) == 1 and diffs[0]["unit"] == "noemoji"
    assert "-subject " in diffs[0]["diff"] and "+subject done" in diffs[0]["diff"]
    assert cli_main(["log"]) == 0
    out = capsys.readouterr().out
    assert f"  path: {msg}" in out
    for line in diffs[0]["diff"].splitlines():
        assert f"  {line}" in out


def test_transform_honors_attributes_and_protects_unstaged(repo, home):
    installer.install(str(transform_unit(home / "u")))
    (repo / ".gitattributes").write_text("keep -noemoji\n")
    stage(repo, "keep", f"{EMOJI}\n")
    assert dispatcher.dispatch("pre-commit", []) == 0
    assert git("show", ":keep").stdout == f"{EMOJI}\n"
    stage(repo, "f", f"{EMOJI}\n")
    (repo / "f").write_text(f"{EMOJI}\nmore\n")
    assert dispatcher.dispatch("pre-commit", []) == 1
    assert (repo / "f").read_text() == f"{EMOJI}\nmore\n"


def test_transform_check_only(repo, home):
    installer.install(str(transform_unit(home / "u", mutating=False)))
    stage(repo, "f", f"{EMOJI}\n")
    assert dispatcher.dispatch("pre-commit", []) == 1
    assert (repo / "f").read_text() == f"{EMOJI}\n"


def test_message_below_scissors_is_left_alone(repo, home):
    installer.install(str(transform_unit(home / "u")))
    message = home / "MSG"
    tail = f"# ------------------------ >8 ------------------------\n+{EMOJI}\n"
    message.write_text(f"s {EMOJI}\n" + tail, encoding="utf-8")
    assert dispatcher.dispatch("commit-msg", [str(message)]) == 0
    assert message.read_text(encoding="utf-8") == "s \n" + tail


def test_merge_is_stopped_after_fixing_then_commit_finishes(repo, home):
    git("checkout", "-qb", "topic")
    stage(repo, "t", f"{EMOJI}t\n")
    git("commit", "-qm", "topic")
    git("checkout", "-q", "main")
    stage(repo, "m", "m\n")
    git("commit", "-qm", "main")
    installer.install(str(transform_unit(home / "u")))
    assert git("merge", "--no-edit", "topic", check=False).returncode != 0
    assert git("log", "-1", "--format=%s").stdout == "main\n"
    git("commit", "-qm", "merge")
    assert git("show", "HEAD:t").stdout == "t\n"


# --- manifest, trust ---

@pytest.mark.parametrize("change, message", [
    (('entry = "hook.sh"', 'entry = "/bin/sh"'), "inside the unit dir"),
    (('entry = "hook.sh"', 'entry = "../../x"'), "inside the unit dir"),
    (("mutating = false", 'mutating = "false"'), "must be bool"),
    (("priority = 100", 'priority = "1"'), "must be int"),
])
def test_manifest_is_strict(tmp_path, change, message):
    folder = make_unit(tmp_path / "u")
    manifest = folder / "githook_forge.toml"
    manifest.write_text(manifest.read_text().replace(*change))
    with pytest.raises(ValueError, match=message):
        load_and_validate(folder)


def test_transform_manifest_rejects_code_and_unstable_maps(tmp_path):
    with pytest.raises(ValueError, match="entry is not allowed"):
        load_and_validate(transform_unit(tmp_path / "a", extra='entry = "x.py"\n'))
    folder = transform_unit(tmp_path / "b")
    manifest = folder / "githook_forge.toml"
    manifest.write_text(manifest.read_text().replace('"strip"', '"map"') + 'replace_map = { "a" = "aa" }\n')
    with pytest.raises(ValueError, match="transformed again"):
        load_and_validate(folder)


def test_exec_units_need_trust(home):
    unit = str(make_unit(home / "u", name="u"))
    with pytest.raises(installer.TrustRequired):
        installer.install(unit)
    assert Registry().get("u") is None
    assert installer.install(unit, no_exec=True)["state"] == "disabled"
    with pytest.raises(installer.InstallError):
        installer.enable("u")
    assert installer.enable("u", trust=True)
    Registry().set_state("u", "disabled")
    assert installer.install(unit, trust=True)["state"] == "disabled"    # reinstall keeps it off


def test_symlink_out_of_unit_is_refused(home):
    folder = make_unit(home / "u")
    (home / "secret").write_text("s")
    (folder / "link").symlink_to(home / "secret")
    with pytest.raises(ValueError, match="symlink"):
        installer.install(str(folder), trust=True)


def test_git_checkout_copy_skips_ignored_files(home):
    folder = make_unit(home / "u", name="u")
    (folder / ".gitignore").write_text("junk/\n")
    (folder / "junk").mkdir()
    (folder / "junk" / "big").write_text("x")
    git("init", "-q", str(folder))
    installer.install(str(folder), trust=True)
    assert not (Registry().unit_dir("u") / "junk").exists()
    assert (Registry().unit_dir("u") / "hook.sh").is_file()


def test_signatures(home):
    key = home / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    folder = make_unit(home / "u", name="u")
    with pytest.raises(installer.InstallError, match="signature is required"):
        installer.install(str(folder), trust=True, require_signature=True)
    trust.sign(folder, key)
    assert trust.verify_signature(folder) == ("unknown-key", None)
    assert cli_main(["trust", "dev@example.com", f"{key}.pub"]) == 0
    assert installer.install(str(folder), trust=True, require_signature=True)["signer"] == "dev@example.com"
    (folder / "hook.sh").write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(trust.SignatureError):
        installer.install(str(folder), trust=True)


# --- limits ---

def test_environment_is_scrubbed_and_timeout_enforced(repo, home, monkeypatch):
    monkeypatch.setenv("SECRET_TOKEN", "s3cret")
    out = home / "env"
    folder = make_unit(home / "u", name="u", hooks=("post-commit",),
                       script=f'#!/bin/sh\necho "[$SECRET_TOKEN]" > "{out}"\nsleep 30\n')
    manifest = folder / "githook_forge.toml"
    manifest.write_text(manifest.read_text() + "timeout = 1\n")
    installer.install(str(folder), trust=True)
    assert dispatcher.dispatch("post-commit", []) == 2
    assert out.read_text() == "[]\n"
    assert any(e["event"] == "unit_timeout" for e in read_log())


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("sandbox-exec"), reason="macOS sandbox")
def test_sandbox_blocks_outside_writes(repo, home):
    outside = Path.home() / f".githook_forge_sandbox_probe_{os.getpid()}"
    folder = make_unit(home / "u", name="u", hooks=("post-commit",),
                       script=f'#!/bin/sh\necho in > inside\necho out > "{outside}" 2>/dev/null\n'
                              'echo x > .git/hooks/planted 2>/dev/null\ntrue\n')
    installer.install(str(folder), trust=True, sandboxed=True)
    try:
        assert dispatcher.dispatch("post-commit", []) == 0
        assert (repo / "inside").exists()
        assert not outside.exists()
        assert not (repo / ".git" / "hooks" / "planted").exists()
    finally:
        outside.unlink(missing_ok=True)


# --- sources ---

def _publish(work: Path, version: str, tag: str):
    manifest = work / "githook_forge.toml"
    text = manifest.read_text()
    old = text.split('version = "')[1].split('"')[0]
    manifest.write_text(text.replace(f'version = "{old}"', f'version = "{version}"'))
    git("add", "-A", cwd=work)
    git("commit", "-qm", version, cwd=work)
    git("tag", tag, cwd=work)


def test_github_release_install_and_update(repo, home, monkeypatch):
    work = home / "server" / "me" / "thing.git"
    make_unit(work, name="thing")
    git("init", "-q", cwd=work)
    _publish(work, "1.0.0", "v1.0.0")
    latest = ["v1.0.0"]
    monkeypatch.setattr(sources, "GITHUB_URL", f"file://{home}/server")
    monkeypatch.setattr(sources, "latest_release", lambda owner, name: latest[0])
    record = installer.install("github:me/thing", trust=True)
    assert (record["ref"], len(record["commit"])) == ("v1.0.0", 40)
    assert not (Registry().unit_dir("thing") / ".git").exists()
    assert installer.update("thing")["status"] == "current"
    _publish(work, "1.1.0", "v1.1.0")
    latest[0] = "v1.1.0"
    assert installer.update("thing")["status"] == "available"
    assert Registry().get("thing")["version"] == "1.0.0"
    assert installer.update("thing", trust=True)["status"] == "updated"
    assert Registry().get("thing")["version"] == "1.1.0"


def test_pypi_source(home, monkeypatch):
    folder = make_unit(home / "pkg-1.0.0", name="pkg")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        tar.add(folder, arcname="pkg-1.0.0")
    archive = buffer.getvalue()
    digest = [hashlib.sha256(archive).hexdigest()]
    index = {"info": {"version": "1.0.0"}, "releases": {"1.0.0": [
        {"packagetype": "sdist", "filename": "pkg-1.0.0.tar.gz", "url": "u", "digests": {"sha256": digest[0]}}]}}
    monkeypatch.setattr(sources, "_get", lambda url: archive if url == "u" else json.dumps(index).encode())
    assert installer.install("pypi:pkg", trust=True)["ref"] == "1.0.0"
    index["releases"]["1.0.0"][0]["digests"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="sha256"):
        installer.install("pypi:pkg", trust=True)


@pytest.mark.parametrize("bad", ["github:-x/y", "github:a/b@--upload-pack=x", "pypi:../x"])
def test_bad_sources(bad):
    with pytest.raises(ValueError):
        sources.parse_source(bad)


# --- authoring tools and log ---

@pytest.mark.parametrize("profile", ["exec", "text-transform"])
def test_init_unit_passes_its_own_checks(home, profile):
    folder = home / "starter"
    assert cli_main(["init-unit", str(folder), "--profile", profile, "--ci"]) == 0
    assert cli_main(["verify", str(folder)]) == 0
    assert cli_main(["test", str(folder), "--trust"]) == 0


def test_conformance_catches_non_idempotent_unit(home):
    folder = make_unit(home / "u", name="u", mutating=True, script='#!/bin/sh\necho more >> "$1"\n')
    problems = [p for _, p in conformance.run_tests(folder) if p]
    assert any("idempotent" in p for p in problems)
    assert any("empty message" in name for name, p in conformance.run_tests(folder) if p)


def test_conformance_requires_post_hooks_to_succeed(home):
    folder = make_unit(home / "u", name="u", hooks=("post-merge",),
                       script="#!/bin/sh\ngit rev-parse --verify -q ORIG_HEAD >/dev/null || exit 3\nexit 1\n")
    assert any("expected exit 0, got 1" in (p or "") for _, p in conformance.run_tests(folder))


def test_log_redaction_and_since():
    assert redact(["https://user:tok@host/r.git", "origin"]) == ["https://***@host/r.git", "origin"]
    assert parse_since("2026-01-02") == "2026-01-02T00:00:00Z"
    assert parse_since("1h") < parse_since("5m")


def test_read_log_limit_zero_returns_empty(home):
    from githook_forge.execlog import log_event, read_log
    log_event({"event": "dispatch", "hook": "pre-commit"})
    assert len(read_log()) == 1
    assert read_log(limit=0) == []


@pytest.mark.parametrize("bad_record", [
    {"name": "u", "hooks": ["pre-commit"], "priority": 100},  # missing state/flags/sha256
    {"name": "u", "hooks": ["pre-commit"], "priority": 100, "state": "bogus",
     "mutating": False, "continue_on_error": False, "sha256": "abc", "entry": "hook.py"},
    {"name": "u", "hooks": ["pre-commit"], "priority": 100, "state": "enabled",
     "mutating": False, "continue_on_error": False, "sha256": "abc", "entry": "hook.py",
     "disabled_hooks": "pre-commit"},
    {"name": "u", "hooks": [123], "priority": 100, "state": "enabled",
     "mutating": False, "continue_on_error": False, "sha256": "abc", "entry": "hook.py"},
    {"name": "u", "hooks": ["pre-comit"], "priority": 100, "state": "enabled",
     "mutating": False, "continue_on_error": False, "sha256": "abc", "entry": "hook.py"},
    {"name": "u", "hooks": ["pre-commit"], "priority": 100, "state": "enabled",
     "mutating": False, "continue_on_error": False, "sha256": "abc", "entry": 42},
    {"name": "u", "hooks": ["pre-commit"], "priority": 100, "state": "enabled",
     "mutating": False, "continue_on_error": False, "sha256": "abc", "entry": "hook.py",
     "timeout": "fast"},
    {"name": "u", "hooks": ["commit-msg"], "priority": 100, "state": "enabled",
     "mutating": False, "continue_on_error": False, "sha256": "abc",
     "profile": "text-transform", "transform": {"mode": "map", "replace_map": []}},
    {"name": "u", "hooks": ["post-commit"], "priority": 100, "state": "enabled",
     "mutating": True, "continue_on_error": False, "sha256": "abc",
     "profile": "text-transform", "transform": {"mode": "map", "replace_map": {"a": "b"}}},
])
def test_malformed_registry_record_raises_registry_error(home, bad_record):
    import json
    from githook_forge.registry import Registry, RegistryError
    reg = Registry()
    reg.file.parent.mkdir(parents=True, exist_ok=True)
    reg.file.write_text(json.dumps({"schema": 1, "units": {"u": bad_record}}), encoding="utf-8")
    with pytest.raises(RegistryError):
        reg.load()


def test_sandbox_timeout_kills_process_group_without_ps(home):
    import os
    import sys
    from githook_forge import sandbox
    pid_file = home / "grandchild.pid"
    script = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(30)\n"
    )
    rc, timed_out = sandbox.run([sys.executable, "-c", script], None, os.environ.copy(), timeout=1)
    assert (rc, timed_out) == (2, True)
    if pid_file.exists():
        gpid = int(pid_file.read_text().strip())
        with pytest.raises(ProcessLookupError):
            os.kill(gpid, 0)
