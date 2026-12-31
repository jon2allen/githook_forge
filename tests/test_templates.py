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
    "block-text": ["--text", "WIP"],
    "block-branch": ["--branch", "main", "--branch", "release"],
    "commit-summary": [],
    "notify": ["--message", "done"],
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
    (["--pattern", "block-text", "--hook", "pre-push"], "not supported for pre-push"),
    (["--pattern", "block-branch", "--hook", "pre-commit"], "not supported for pre-commit"),
    (["--pattern", "notify", "--branch", "main"], "takes --message, not --branch"),
    (["--pattern", "commit-summary", "--text", "x"], "takes no options"),
    (["--pattern", "block-branch", "--text", "x"], "takes --branch, not --text"),
    (["--pattern", "block-branch", "--branch", ""], "needs a branch name"),
    (["--pattern", "block-branch", "--branch", "two words"], "needs a branch name"),
])
def test_bad_combinations_say_what_to_do(home, capsys, args, expected):
    folder = home / "bad"
    assert cli_main(["init-unit", str(folder), *args]) == 1
    assert expected in capsys.readouterr().err
    assert not folder.exists()                            # nothing half-written


def test_notify_without_a_message_is_silent_but_valid(home):
    folder = generate(home / "quiet-notice", "--pattern", "notify")
    assert run_hook(folder).stdout == ""
    assert load_and_validate(folder).continue_on_error is True


def test_blocker_manifests_are_non_mutating_and_post_hooks_never_block(home):
    blocker = load_and_validate(generate(home / "block", "--pattern", "block-text",
                                         "--text", "x", "--hook", "pre-commit"))
    assert blocker.mutating is False
    summary = load_and_validate(generate(home / "summary", "--pattern", "commit-summary"))
    assert (summary.mutating, summary.continue_on_error) == (False, True)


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
    "unicode ünïcode 中文",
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
    assert engine.apply("WIP here and TODO there, fine\n") == "draft here and  there, fine\n"
    assert engine.apply(engine.apply("WIP x")) == engine.apply("WIP x")


# --- Phase 2: blockers and post-hooks ---

def run_hook(folder: Path, *args, stdin: str = "", env=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(folder / "hook.py"), *map(str, args)],
                          input=stdin, capture_output=True, text=True,
                          env=dict(os.environ, **(env or {})))


def staged(*paths: str) -> str:
    return "".join(path + "\0" for path in paths)


def test_block_text_checks_the_staged_copy_not_the_working_file(home, repo):
    folder = generate(home / "no-marker", "--pattern", "block-text",
                      "--hook", "pre-commit", "--text", "DO NOT COMMIT")
    (repo / "a.txt").write_text("DO NOT COMMIT\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], check=True)
    (repo / "a.txt").write_text("clean now\n", encoding="utf-8")     # unstaged fix
    blocked = run_hook(folder, stdin=staged("a.txt"))
    assert (blocked.returncode, "blocked" in blocked.stderr) == (1, True)

    subprocess.run(["git", "add", "a.txt"], check=True)              # fix staged
    assert run_hook(folder, stdin=staged("a.txt")).returncode == 0


def test_block_text_allows_a_marker_only_in_the_working_file(home, repo):
    folder = generate(home / "no-marker", "--pattern", "block-text",
                      "--hook", "pre-commit", "--text", "DO NOT COMMIT")
    (repo / "b.txt").write_text("clean\n", encoding="utf-8")
    subprocess.run(["git", "add", "b.txt"], check=True)
    (repo / "b.txt").write_text("DO NOT COMMIT\n", encoding="utf-8")
    assert run_hook(folder, stdin=staged("b.txt")).returncode == 0


def test_block_text_skips_binary_blobs(home, repo):
    folder = generate(home / "no-marker", "--pattern", "block-text",
                      "--hook", "pre-commit", "--text", "DO NOT COMMIT")
    (repo / "blob.bin").write_bytes(b"\x00\x01DO NOT COMMIT\x02\n")
    subprocess.run(["git", "add", "blob.bin"], check=True)
    assert run_hook(folder, stdin=staged("blob.bin")).returncode == 0


def test_block_text_without_a_marker_blocks_nothing(home, repo):
    folder = generate(home / "quiet", "--pattern", "block-text", "--hook", "pre-commit")
    (repo / "c.txt").write_text("DO NOT COMMIT\n", encoding="utf-8")
    subprocess.run(["git", "add", "c.txt"], check=True)
    assert run_hook(folder, stdin=staged("c.txt")).returncode == 0


def test_block_text_message_hook_ignores_comments_and_the_diff(home):
    folder = generate(home / "no-marker", "--pattern", "block-text",
                      "--hook", "commit-msg", "--text", "DO NOT COMMIT")
    clean = message(folder / "clean", "Subject\n\n# DO NOT COMMIT\n"
                                      "# ------- >8 -------\n"
                                      "+DO NOT COMMIT in the diff\n")
    assert run_hook(folder, clean).returncode == 0

    bad = message(folder / "bad", "DO NOT COMMIT here\n")
    blocked = run_hook(folder, bad)
    assert (blocked.returncode, "the message contains" in blocked.stderr) == (1, True)


def test_block_branch_blocks_updates_and_deletes(home):
    folder = generate(home / "protect", "--pattern", "block-branch",
                      "--branch", "main", "--branch", "refs/heads/release")
    sha, zero = "a" * 40, "0" * 40
    update = f"refs/heads/main {sha} refs/heads/main {sha}\n"
    blocked = run_hook(folder, "origin", "https://example.com/r.git", stdin=update)
    assert (blocked.returncode, "update" in blocked.stderr) == (1, True)

    delete = f"(delete) {zero} refs/heads/release {sha}\n"
    blocked = run_hook(folder, "origin", "url", stdin=delete)
    assert (blocked.returncode, "delete" in blocked.stderr) == (1, True)

    feature = f"refs/heads/feature {sha} refs/heads/feature {sha}\n"
    assert run_hook(folder, "origin", "url", stdin=feature).returncode == 0
    tag = f"refs/tags/v1 {sha} refs/tags/v1 {sha}\n"
    assert run_hook(folder, "origin", "url", stdin=tag).returncode == 0
    assert run_hook(folder, "origin", "url", stdin="garbage\n").returncode == 0


def test_block_branch_rebase_uses_argv_or_the_current_branch(home, repo):
    folder = generate(home / "protect", "--pattern", "block-branch",
                      "--hook", "pre-rebase", "--branch", "main")
    assert run_hook(folder, "main").returncode == 1                   # rebasing main
    assert run_hook(folder, "main", "feature").returncode == 0        # rebasing feature
    assert run_hook(folder, "main").returncode == 1                   # still on main
    subprocess.run(["git", "checkout", "-q", "-b", "feature"], check=True)
    assert run_hook(folder, "main").returncode == 0


def test_commit_summary_prints_the_new_commit(home, repo):
    folder = generate(home / "summary", "--pattern", "commit-summary")
    (repo / "s.txt").write_text("s\n", encoding="utf-8")
    subprocess.run(["git", "add", "s.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "a summary subject"], check=True)
    out = run_hook(folder)
    assert out.returncode == 0
    assert "a summary subject" in out.stdout
    assert "file changed" in out.stdout
    assert run_hook(folder, "ignored-argument").returncode == 0


@pytest.mark.parametrize("hook_name", ["post-commit", "post-merge"])
def test_notify_always_prints_and_never_blocks(home, hook_name):
    folder = generate(home / "notice", "--pattern", "notify", "--hook", hook_name,
                      "--message", "remember to run the tests")
    out = run_hook(folder, "0")
    assert (out.returncode, out.stdout.strip()) == (0, "remember to run the tests")
    assert run_hook(folder).returncode == 0


def test_notify_post_checkout_only_on_branch_switches(home):
    folder = generate(home / "notice", "--pattern", "notify", "--hook", "post-checkout",
                      "--message", "switched")
    assert run_hook(folder, "a" * 40, "b" * 40, "1").stdout.strip() == "switched"
    assert run_hook(folder, "a" * 40, "b" * 40, "0").stdout == ""
    assert run_hook(folder).returncode == 0


# --- Phase 2 through the forge ---

def test_installed_pre_commit_blocker_stops_a_real_commit(home, repo):
    folder = generate(home / "no-marker", "--pattern", "block-text",
                      "--hook", "pre-commit", "--text", "DO NOT COMMIT")
    installer.install(str(folder), trust=True)
    (repo / "w.txt").write_text("DO NOT COMMIT\n", encoding="utf-8")
    subprocess.run(["git", "add", "w.txt"], check=True)
    failed = subprocess.run(["git", "commit", "-m", "should fail"], capture_output=True, text=True)
    assert failed.returncode != 0
    assert "blocked" in failed.stderr
    assert subprocess.run(["git", "log", "--format=%s"], capture_output=True, text=True,
                          check=True).stdout.strip() == "initial"

    (repo / "w.txt").write_text("clean\n", encoding="utf-8")
    subprocess.run(["git", "add", "w.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "now it works"], check=True)


def test_installed_block_branch_stops_a_real_push(home, repo, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "remote", "add", "origin", str(remote)], check=True)
    folder = generate(home / "protect", "--pattern", "block-branch",
                      "--hook", "pre-push", "--branch", "main")
    installer.install(str(folder), trust=True)

    blocked = subprocess.run(["git", "push", "origin", "main"], capture_output=True, text=True)
    assert blocked.returncode != 0
    assert "blocked" in blocked.stderr
    refs = subprocess.run(["git", "--git-dir", str(remote), "for-each-ref"],
                          capture_output=True, text=True, check=True).stdout
    assert refs == ""

    subprocess.run(["git", "checkout", "-q", "-b", "feature"], check=True)
    (repo / "f.txt").write_text("f\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "on a branch"], check=True)
    allowed = subprocess.run(["git", "push", "origin", "feature"], capture_output=True, text=True)
    assert allowed.returncode == 0, allowed.stderr


# --- Phase 3: one unit, several hooks ---

def test_one_unit_can_serve_both_message_hooks(home):
    folder = generate(home / "signature", "--pattern", "append",
                      "--hook", "commit-msg", "--hook", "prepare-commit-msg",
                      "--text", "Signed")
    unit = load_and_validate(folder)
    assert unit.hooks == ["commit-msg", "prepare-commit-msg"]
    assert cli_main(["verify", str(folder)]) == 0
    assert cli_main(["test", str(folder), "--trust"]) == 0


def test_repeated_hooks_are_deduplicated(home):
    folder = generate(home / "twice", "--pattern", "append",
                      "--hook", "commit-msg", "--hook", "commit-msg")
    assert load_and_validate(folder).hooks == ["commit-msg"]


def test_multi_hook_append_signs_a_commit_once(home, repo):
    folder = generate(home / "signature", "--pattern", "append",
                      "--hook", "commit-msg", "--hook", "prepare-commit-msg",
                      "--text", "Signed")
    installer.install(str(folder), trust=True)
    (repo / "m.txt").write_text("m\n", encoding="utf-8")
    subprocess.run(["git", "add", "m.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "only once"], check=True)
    assert log_body() == "only once\n\nSigned\n\n"


def test_multi_hook_prefix_does_not_double_up(home, repo):
    folder = generate(home / "ticket", "--pattern", "prefix",
                      "--hook", "commit-msg", "--hook", "prepare-commit-msg",
                      "--text", "[ABC-1] ")
    installer.install(str(folder), trust=True)
    (repo / "n.txt").write_text("n\n", encoding="utf-8")
    subprocess.run(["git", "add", "n.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "subject"], check=True)
    assert log_body() == "[ABC-1] subject\n\n"


def test_multi_hook_prefix_skips_the_empty_editor_buffer(home, repo, tmp_path):
    folder = generate(home / "ticket", "--pattern", "prefix",
                      "--hook", "commit-msg", "--hook", "prepare-commit-msg",
                      "--text", "[ABC-1] ")
    installer.install(str(folder), trust=True)
    editor = tmp_path / "saw.sh"
    editor.write_text('#!/bin/sh\nprintf "editor subject\\n\\n" > "$1"\n', encoding="utf-8")
    editor.chmod(0o755)
    (repo / "o.txt").write_text("o\n", encoding="utf-8")
    subprocess.run(["git", "add", "o.txt"], check=True)
    commit_with_editor(repo, editor, "-v")
    # prepare-commit-msg skipped the empty buffer, commit-msg then prefixed the result
    assert log_body() == "[ABC-1] editor subject\n\n"


def test_multi_hook_block_text_checks_both_inputs(home, repo):
    folder = generate(home / "no-marker", "--pattern", "block-text",
                      "--hook", "pre-commit", "--hook", "commit-msg",
                      "--text", "DO NOT COMMIT")
    assert load_and_validate(folder).hooks == ["pre-commit", "commit-msg"]
    assert cli_main(["test", str(folder), "--trust"]) == 0

    (repo / "p.txt").write_text("DO NOT COMMIT\n", encoding="utf-8")
    subprocess.run(["git", "add", "p.txt"], check=True)
    staged_hit = run_hook(folder, stdin=staged("p.txt"),
                          env={"GITHOOK_FORGE_HOOK": "pre-commit"})
    assert staged_hit.returncode == 1

    clean = message(folder / "clean", "nothing to see\n")
    assert run_hook(folder, clean, env={"GITHOOK_FORGE_HOOK": "commit-msg"}).returncode == 0
    bad = message(folder / "bad", "DO NOT COMMIT here\n")
    hit = run_hook(folder, bad, env={"GITHOOK_FORGE_HOOK": "commit-msg"})
    assert (hit.returncode, "the message contains" in hit.stderr) == (1, True)


def test_multi_hook_block_branch_covers_both_hooks(home, repo):
    folder = generate(home / "protect", "--pattern", "block-branch",
                      "--hook", "pre-push", "--hook", "pre-rebase",
                      "--branch", "main")
    assert load_and_validate(folder).hooks == ["pre-push", "pre-rebase"]
    assert cli_main(["test", str(folder), "--trust"]) == 0

    sha, zero = "a" * 40, "0" * 40
    refs = f"refs/heads/main {sha} refs/heads/main {sha}\n"
    push = run_hook(folder, "origin", "url", stdin=refs,
                    env={"GITHOOK_FORGE_HOOK": "pre-push"})
    assert (push.returncode, "refusing to push" in push.stderr) == (1, True)
    deleting = f"(delete) {zero} refs/heads/main {sha}\n"
    delete = run_hook(folder, "origin", "url", stdin=deleting,
                      env={"GITHOOK_FORGE_HOOK": "pre-push"})
    assert (delete.returncode, "delete" in delete.stderr) == (1, True)

    rebase = run_hook(folder, "main", env={"GITHOOK_FORGE_HOOK": "pre-rebase"})
    assert rebase.returncode == 1
    assert run_hook(folder, "main", "feature",
                    env={"GITHOOK_FORGE_HOOK": "pre-rebase"}).returncode == 0


def test_multi_hook_transform_is_just_a_manifest(home):
    folder = generate(home / "cleaner", "--pattern", "transform",
                      "--hook", "pre-commit", "--hook", "commit-msg",
                      "--text", "WIP=draft")
    unit = load_and_validate(folder)
    assert (unit.profile, unit.hooks) == ("text-transform", ["pre-commit", "commit-msg"])
    assert not (folder / "hook.py").exists()
    assert cli_main(["test", str(folder)]) == 0


def test_an_unsupported_hook_names_the_supported_ones(home, capsys):
    assert cli_main(["init-unit", str(home / "bad"), "--pattern", "notify",
                     "--hook", "post-commit", "--hook", "pre-push"]) == 1
    message = capsys.readouterr().err
    assert "not supported for pre-push" in message
    assert "Supported hooks: post-commit, post-merge, post-checkout" in message
    assert not (home / "bad").exists()


# --- Phase 3: presets ---

@pytest.mark.parametrize("preset", sorted(templates.PRESETS))
def test_presets_generate_a_valid_unit(home, preset):
    folder = generate(home / preset, "--preset", preset)
    unit = load_and_validate(folder)
    assert unit.hooks == templates.PRESETS[preset]["hooks"]
    assert cli_main(["verify", str(folder)]) == 0
    assert cli_main(["test", str(folder), "--trust"]) == 0


def test_preset_can_be_tuned_with_its_option(home):
    folder = generate(home / "signature", "--preset", "append-signature",
                      "--text", "Crafted by Someone Else")
    assert 'TEXT = "Crafted by Someone Else"' in (folder / "hook.py").read_text()


def test_preset_and_pattern_are_mutually_exclusive(home, capsys):
    assert cli_main(["init-unit", str(home / "bad"), "--preset", "no-wip",
                     "--pattern", "block-text"]) == 1
    assert "already fixes --pattern" in capsys.readouterr().err


def test_append_signature_preset_signs_a_real_commit(home, repo):
    folder = generate(home / "signature", "--preset", "append-signature")
    installer.install(str(folder), trust=True)
    (repo / "q.txt").write_text("q\n", encoding="utf-8")
    subprocess.run(["git", "add", "q.txt"], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "preset commit"], check=True)
    assert log_body() == "preset commit\n\nCrafted by Jon Allen\n\n"


# --- an empty setting is announced, not discovered later ---

@pytest.mark.parametrize("args,setting,flag,effect", [
    (["--pattern", "append"], "TEXT", "--text", "does nothing"),
    (["--pattern", "prefix", "--hook", "prepare-commit-msg"], "TEXT", "--text",
     "does nothing"),
    (["--pattern", "block-text", "--hook", "pre-commit"], "MARKER", "--text",
     "blocks nothing"),
    (["--pattern", "block-branch", "--hook", "pre-push"], "BRANCHES", "--branch",
     "protects nothing"),
    (["--pattern", "notify", "--hook", "post-commit"], "MESSAGE", "--message",
     "prints nothing"),
])
def test_an_empty_setting_is_announced(home, capsys, args, setting, flag, effect):
    folder = home / "starter"
    assert cli_main(["init-unit", str(folder), *args]) == 0
    err = capsys.readouterr().err
    assert f"note: {setting} is empty, so this unit {effect}" in err
    assert f"{folder / 'hook.py'}, or regenerate with {flag}" in err
    # the unit is still written and still valid, it just does not do anything yet
    assert (folder / "hook.py").is_file()
    assert cli_main(["verify", str(folder)]) == 0


@pytest.mark.parametrize("args", [
    ["--pattern", "append", "--text", "Signed"],
    ["--pattern", "block-text", "--text", "WIP"],
    ["--pattern", "block-branch", "--branch", "main"],
    ["--pattern", "notify", "--message", "done"],
    ["--pattern", "transform"],
    ["--pattern", "commit-summary"],
    ["--preset", "append-signature"],
    ["--preset", "no-wip"],
    ["--preset", "protect-main"],
])
def test_a_configured_unit_is_quiet(home, capsys, args):
    assert cli_main(["init-unit", str(home / "starter"), *args]) == 0
    assert capsys.readouterr().err == ""


def test_the_note_points_at_the_settings_block(home, capsys):
    folder = generate(home / "signature", "--pattern", "append")
    hook_source = (folder / "hook.py").read_text()
    assert 'TEXT = ""' in hook_source
    assert "nothing configured yet" in hook_source
    assert "note: TEXT is empty" in capsys.readouterr().err


@pytest.mark.parametrize("args,setting", [
    (["--pattern", "block-text", "--hook", "pre-commit", "--text", "   "], "MARKER"),
    (["--pattern", "notify", "--hook", "post-commit", "--message", " \t "], "MESSAGE"),
    (["--pattern", "append", "--text", "   "], "TEXT"),
])
def test_whitespace_only_setting_is_announced(home, capsys, args, setting):
    assert cli_main(["init-unit", str(home / "blank"), *args]) == 0
    assert f"note: {setting} is empty" in capsys.readouterr().err
