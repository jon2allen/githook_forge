"""`init-unit --hook/--pattern`: generated starters, their safety rules and errors."""
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from githook_forge import conformance, installer, templates
from githook_forge.cli import main as cli_main
from githook_forge.manifest import load_and_validate
from githook_forge.transform import Transform
from test_githook_forge import home, make_unit  # noqa: F401  (fixture)

# What `init-unit` wrote before patterns existed. These strings are the promise
# that a caller who passes none of the new flags sees no change.
LEGACY_EXEC_MANIFEST = (
    'schema = 1\nname = "{name}"\nversion = "0.1.0"\nprofile = "exec"\n'
    'hooks = ["commit-msg"]\npriority = 100\nmutating = false\n'
    'continue_on_error = false\nentry = "hook.py"\n')
LEGACY_EXEC_ENTRY = (
    '#!/usr/bin/env python3\n"""commit-msg: block a message that says WIP."""\n'
    'import sys\nfrom pathlib import Path\n\n\ndef main() -> int:\n'
    '    if "WIP" in Path(sys.argv[1]).read_text(encoding="utf-8"):\n'
    '        print("blocked: message says WIP", file=sys.stderr)\n'
    '        return 1\n    return 0\n\n\nif __name__ == "__main__":\n'
    '    raise SystemExit(main())\n')
LEGACY_TRANSFORM_MANIFEST = (
    'schema = 1\nname = "{name}"\nversion = "0.1.0"\nprofile = "text-transform"\n'
    'hooks = ["pre-commit", "commit-msg"]\npriority = 100\nmutating = true\n\n'
    '[transform]\nmode = "strip"                       # strip | space | map\n'
    'strip_ranges = [[0x1F300, 0x1FAFF]]  # inclusive codepoint ranges\n')

NASTY = 'quote " and \' and """ and back\\slash\nsecond line\ttabbed'


def generate(folder: Path, *args) -> Path:
    assert cli_main(["init-unit", str(folder), *args]) == 0
    return folder


def hook(folder: Path, *args, stdin: bytes | None = None) -> int:
    """Run a generated unit's entry point the way the dispatcher would."""
    return subprocess.run([sys.executable, str(folder / "hook.py"), *map(str, args)],
                          input=stdin, capture_output=True).returncode


def message(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


# --- backward compatibility ---

def test_no_new_flags_writes_the_same_unit(home):
    folder = generate(home / "starter")
    assert (folder / "githook_forge.toml").read_text() == LEGACY_EXEC_MANIFEST.format(name="starter")
    assert (folder / "hook.py").read_text() == LEGACY_EXEC_ENTRY
    assert stat.S_IMODE((folder / "hook.py").stat().st_mode) & 0o111
    assert not (folder / ".github").exists()

    transformed = generate(home / "cleaner", "--profile", "text-transform")
    assert (transformed / "githook_forge.toml").read_text() == \
        LEGACY_TRANSFORM_MANIFEST.format(name="cleaner")
    assert not (transformed / "hook.py").exists()


def test_ci_flag_still_works_with_a_pattern(home):
    folder = generate(home / "with-ci", "--pattern", "append", "--text", "x", "--ci")
    assert (folder / ".github" / "workflows" / "unit.yml").is_file()
    assert cli_main(["verify", str(folder)]) == 0


# --- the matrix: every supported pattern/hook combination is valid and conformant ---

COMBINATIONS = sorted((pattern, hook)
                      for pattern, spec in templates.PATTERNS.items()
                      for hook in spec.hooks)


PATTERN_OPTIONS = {
    "append": ["--text", "Crafted by Jon Allen"],
    "prefix": ["--text", "[main] "],
    "transform": ["--text", "WIP=draft"],
}


@pytest.mark.parametrize("pattern,hook", COMBINATIONS)
def test_generated_unit_passes_its_own_checks(home, pattern, hook):
    folder = home / f"{pattern}-{hook}"
    generate(folder, "--pattern", pattern, "--hook", hook, *PATTERN_OPTIONS[pattern])
    manifest = (folder / "githook_forge.toml").read_text()
    unit = load_and_validate(folder)
    assert unit.profile == templates.PATTERNS[pattern].profile
    assert unit.hooks == [hook]
    assert ("profile = \"text-transform\"" in manifest) == (pattern == "transform")
    assert (folder / "hook.py").exists() == (pattern != "transform")
    assert cli_main(["verify", str(folder)]) == 0
    assert cli_main(["test", str(folder), "--trust"]) == 0


def test_transform_needs_no_trust_but_append_does(home):
    cleaner = generate(home / "cleaner", "--pattern", "transform", "--text", "WIP=draft")
    assert cli_main(["test", str(cleaner)]) == 0          # no code, so no --trust

    signature = generate(home / "signature", "--pattern", "append", "--text", "x")
    assert cli_main(["test", str(signature)]) == 1       # runs code, so trust first


@pytest.mark.parametrize("args,expected", [
    (["--pattern", "append", "--hook", "pre-push"], "not supported for pre-push"),
    (["--pattern", "prefix", "--hook", "post-commit"], "Supported hooks: commit-msg"),
    (["--pattern", "transform", "--hook", "prepare-commit-msg"], "not supported"),
    (["--pattern", "transform", "--profile", "exec"], "generates a text-transform unit"),
    (["--pattern", "append", "--profile", "text-transform"], "generates a exec unit"),
    (["--hook", "commit-msg"], "needs --pattern"),
    (["--pattern", "append", "--text", ""], "must not be empty"),
    (["--pattern", "append", "--text", "a", "--text", "b"], "takes one --text"),
    (["--pattern", "transform", "--text", "no-pair"], "OLD=NEW"),
    (["--pattern", "transform", "--text", "=x"], "needs text before '='"),
])
def test_bad_combinations_say_what_to_do(home, capsys, args, expected):
    folder = home / "bad"
    assert cli_main(["init-unit", str(folder), *args]) == 1
    assert expected in capsys.readouterr().err
    assert not folder.exists()                            # nothing half-written


# --- --text never breaks the generated file ---

def test_text_is_escaped(home):
    folder = generate(home / "nasty", "--pattern", "append", "--hook", "commit-msg",
                      "--text", NASTY)
    source = (folder / "hook.py").read_text()
    compile(source, "hook.py", "exec")
    msg = message(folder / "msg", "Subject\n")
    assert hook(folder, msg) == 0
    assert msg.read_text() == f"Subject\n\n{NASTY}\n"


@pytest.mark.parametrize("text", [
    'ends with a backslash \\',
    'two """ triple quotes',
    "single ' and double \" quotes",
    "tab\there",
    "unicode - ",
    "x" * 500,
])
def test_awkward_text_round_trips(home, text):
    folder = generate(home / "awkward", "--pattern", "prefix", "--text", text)
    compile((folder / "hook.py").read_text(), "hook.py", "exec")
    msg = message(folder / "msg", "Body\n")
    assert hook(folder, msg) == 0
    assert msg.read_text() == text + "Body\n"


def test_multiline_text_appends_every_line(home):
    folder = generate(home / "multi", "--pattern", "append", "--text", "one\ntwo")
    msg = message(folder / "msg", "Subject\n")
    assert hook(folder, msg) == 0
    assert msg.read_text() == "Subject\n\none\ntwo\n"


# --- the generated behaviour, hook by hook ---

def test_append_ignores_comments_and_scissors(home):
    folder = generate(home / "signature", "--pattern", "append", "--hook", "commit-msg",
                      "--text", "Crafted by Jon Allen")
    text = ("Subject line\n"
            "\n"
            "# Please enter the commit message\n"
            "# ------------------------ >8 ------------------------\n"
            "# do not modify the line above\n"
            "diff --git a/x b/x\n")
    msg = message(folder / "msg", text)
    assert hook(folder, msg) == 0
    assert msg.read_text() == (
        "Subject line\n"
        "\n"
        "Crafted by Jon Allen\n"
        "\n"
        "# Please enter the commit message\n"
        "# ------------------------ >8 ------------------------\n"
        "# do not modify the line above\n"
        "diff --git a/x b/x\n")
    before = msg.read_bytes()
    assert hook(folder, msg) == 0
    assert msg.read_bytes() == before                     # idempotent


def test_append_keeps_empty_and_comment_only_messages_empty(home):
    folder = generate(home / "signature", "--pattern", "append", "--text", "trailer")
    empty = message(folder / "empty", "")
    assert hook(folder, empty) == 0
    assert empty.read_bytes() == b""
    comments = message(folder / "comments", "\n# Please enter the commit message\n#\n")
    before = comments.read_bytes()
    assert hook(folder, comments) == 0
    assert comments.read_bytes() == before


def test_append_without_text_is_a_no_op(home):
    folder = generate(home / "quiet", "--pattern", "append")
    msg = message(folder / "msg", "Subject\n")
    assert hook(folder, msg) == 0
    assert msg.read_text() == "Subject\n"
    assert cli_main(["test", str(folder), "--trust"]) == 0


def test_append_requires_a_message_file(home):
    folder = generate(home / "needs-arg", "--pattern", "append", "--text", "x")
    assert hook(folder) == 2


def test_prefix_commit_msg_keeps_comments(home):
    folder = generate(home / "ticket", "--pattern", "prefix", "--hook", "commit-msg",
                      "--text", "[ABC-1] ")
    msg = message(folder / "msg", "Subject\n\n# comment\n")
    assert hook(folder, msg) == 0
    assert msg.read_text() == "[ABC-1] Subject\n\n# comment\n"
    assert hook(folder, msg) == 0
    assert msg.read_text() == "[ABC-1] Subject\n\n# comment\n"


@pytest.mark.parametrize("args,changed", [
    ([], False),                 # empty editor buffer: no source argument
    (["template"], False),       # -t / commit.template: still an empty buffer
    (["merge"], False),
    (["squash"], False),
    (["message"], True),
    (["commit", "HEAD"], True),
])
def test_prefix_prepare_commit_msg_respects_the_source(home, args, changed):
    folder = generate(home / "branch-prefix", "--pattern", "prefix",
                      "--hook", "prepare-commit-msg", "--text", "[main] ")
    msg = message(folder / "msg", "Subject\n")
    assert hook(folder, msg, *args) == 0
    expected = "[main] Subject\n" if changed else "Subject\n"
    assert msg.read_text() == expected


def test_prefix_prepare_commit_msg_leaves_empty_buffers_empty(home):
    folder = generate(home / "branch-prefix", "--pattern", "prefix",
                      "--hook", "prepare-commit-msg", "--text", "[main] ")
    for args in ([], ["template"], ["message"]):
        buffer = message(folder / "buffer", "\n# Please enter the commit message\n#\n")
        before = buffer.read_bytes()
        assert hook(folder, buffer, *args) == 0
        assert buffer.read_bytes() == before


def test_transform_replaces_literals(home):
    folder = generate(home / "cleaner", "--pattern", "transform", "--text", "WIP=draft")
    spec = load_and_validate(folder).transform
    assert spec["mode"] == "map"
    assert spec["replace_map"] == {"WIP": "draft"}


def test_transform_without_text_ships_a_marked_example(home):
    folder = generate(home / "cleaner", "--pattern", "transform")
    manifest = (folder / "githook_forge.toml").read_text()
    assert "placeholder" in manifest
    assert load_and_validate(folder).transform["replace_map"] == {templates.EXAMPLE_PAIR[0]:
                                                                   templates.EXAMPLE_PAIR[1]}


def test_transform_rejects_a_chain(home, capsys):
    assert cli_main(["init-unit", str(home / "chain"), "--pattern", "transform",
                     "--text", "a=b", "--text", "b=c"]) == 1
    assert "transformed again" in capsys.readouterr().err


# --- conformance: the empty message rule now covers prepare-commit-msg ---

def test_conformance_flags_prepare_commit_msg_that_fills_an_empty_message(home):
    folder = make_unit(home / "filler", name="filler", hooks=("prepare-commit-msg",),
                       mutating=True,
                       script='#!/usr/bin/env python3\n'
                              'import sys\nfrom pathlib import Path\n'
                              'p = Path(sys.argv[1])\n'
                              'p.write_text("[x] " + p.read_text())\n')
    problems = dict(conformance.run_tests(folder))
    assert "prepare-commit-msg, empty message" in problems
    assert problems["prepare-commit-msg, empty message"]


def test_conformance_accepts_a_guarded_prepare_commit_msg(home):
    folder = make_unit(home / "guarded", name="guarded", hooks=("prepare-commit-msg",),
                       mutating=True,
                       script='#!/usr/bin/env python3\n'
                              'import sys\nfrom pathlib import Path\n'
                              'p = Path(sys.argv[1])\nt = p.read_text()\n'
                              'if t.strip() and not t.startswith("[x] "):\n'
                              '    p.write_text("[x] " + t)\n')
    assert conformance.run_tests(folder) == [
        ("prepare-commit-msg", None), ("prepare-commit-msg, empty message", None)]


# --- through the forge, in a real repository ---

@pytest.fixture
def repo(home, monkeypatch):
    def git(*args, check=True):
        return subprocess.run(["git", *args], check=check, capture_output=True, text=True)

    git("config", "--global", "user.name", "t")
    git("config", "--global", "user.email", "t@example.com")
    git("config", "--global", "init.defaultBranch", "main")
    path = home / "repo"
    git("init", "-q", str(path))
    monkeypatch.chdir(path)
    git("commit", "-q", "--allow-empty", "-m", "initial")
    return path


def test_installed_append_unit_signs_a_real_commit(home, repo):
    folder = generate(home / "signature", "--pattern", "append",
                      "--text", "Crafted by Jon Allen")
    installer.install(str(folder), trust=True)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "Subject line"], check=True)
    body = subprocess.run(["git", "log", "-1", "--format=%B"], capture_output=True,
                          text=True, check=True).stdout
    assert body == "Subject line\n\nCrafted by Jon Allen\n\n"


def test_installed_transform_unit_cleans_a_real_commit(home, repo):
    folder = generate(home / "cleaner", "--pattern", "transform", "--text", "WIP=draft")
    installer.install(str(folder))            # no --trust: it ships no code
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    subprocess.run(["git", "add", "b.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "WIP: subject"], check=True)
    body = subprocess.run(["git", "log", "-1", "--format=%B"], capture_output=True,
                          text=True, check=True).stdout
    assert body == "draft: subject\n\n"


def commit_with_editor(path: Path, editor: Path, *args) -> None:
    env = dict(os.environ, GIT_EDITOR=str(editor))
    subprocess.run(["git", "commit", *args], check=True, env=env, capture_output=True)


def log_body() -> str:
    return subprocess.run(["git", "log", "-1", "--format=%B"], capture_output=True,
                          text=True, check=True).stdout


def test_append_unit_signs_an_editor_commit_with_comments(home, repo, tmp_path):
    folder = generate(home / "signature", "--pattern", "append",
                      "--text", "Crafted by Jon Allen")
    installer.install(str(folder), trust=True)
    editor = tmp_path / "ed.sh"
    editor.write_text('#!/bin/sh\n{ printf "Subject\\n\\nBody.\\n\\n"; cat "$1"; } > "$1.n"\n'
                      'mv "$1.n" "$1"\n', encoding="utf-8")
    editor.chmod(0o755)
    (repo / "c.txt").write_text("c\n", encoding="utf-8")
    subprocess.run(["git", "add", "c.txt"], check=True)
    commit_with_editor(repo, editor, "-v")
    assert log_body() == "Subject\n\nBody.\n\nCrafted by Jon Allen\n\n"


def test_append_unit_signs_a_message_from_a_file(home, repo, tmp_path):
    folder = generate(home / "signature", "--pattern", "append", "--text", "Signed")
    installer.install(str(folder), trust=True)
    message_file = tmp_path / "msg.txt"
    message_file.write_text("From a file\n", encoding="utf-8")
    (repo / "d.txt").write_text("d\n", encoding="utf-8")
    subprocess.run(["git", "add", "d.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-F", str(message_file)], check=True)
    assert log_body() == "From a file\n\nSigned\n\n"


def test_append_unit_does_not_double_sign_an_amend(home, repo):
    folder = generate(home / "signature", "--pattern", "append", "--text", "Signed")
    installer.install(str(folder), trust=True)
    (repo / "e.txt").write_text("e\n", encoding="utf-8")
    subprocess.run(["git", "add", "e.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "first"], check=True)
    subprocess.run(["git", "commit", "-q", "--amend", "-m", "second"], check=True)
    assert log_body() == "second\n\nSigned\n\n"


def test_transform_keeps_text_it_does_not_match(home):
    folder = generate(home / "cleaner", "--pattern", "transform",
                      "--text", "WIP=draft", "--text", "TODO=")
    engine = Transform(load_and_validate(folder).transform)
    assert engine.apply("WIP here and TODO there - fine\n") == "draft here and  there - fine\n"
    assert engine.apply(engine.apply("WIP x")) == engine.apply("WIP x")

