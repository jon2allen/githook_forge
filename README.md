# githook_forge

One place to manage git hooks. Install, enable, disable and remove hook "units",
which run in a fixed order for every repository, with an execution log and a
terminal UI. Pre-defined templates and presets cover the common jobs out of the
box - message append/prefix, text transforms, text and branch blockers, commit
summaries, and notifications - across all nine hook types, in `exec` or no-code
`text-transform` profiles (full list in [SKILLS.md](SKILLS.md)). Python 3.11+,
standard library only. MIT licensed.

New to client-side git hooks, or never used them before? This repo is for you -
start with the [Git hooks tutorial](docs/githooks-tutorial.md), then the
[Quick start](#quick-start) below.

It works alongside standalone global hooks such as
[emoji](https://github.com/jon2allen/emoji) and
[emdash](https://github.com/jon2allen/emdash): they keep running until you install
the matching unit.

## Docs

- [SKILLS.md](SKILLS.md) - the unit authoring guide: manifest schema v1,
  profiles, patterns, and chaining.
- [Installation notes](docs/installation_notes.md) - clean-slate machine
  prep, version floors, optional nice-to-haves, and a full backout to no
  git hooks.
- [Git hooks tutorial](docs/githooks-tutorial.md) - what each hook type can
  do, with a lifecycle table and per-hook ideas.
- [Hook test writeup](docs/hook-tests.md) - novel tests of every hook
  type, with raw proof logs in
  [docs/hook-test-proofs/](docs/hook-test-proofs/).

### External references

- [Git hooks reference](https://git-scm.com/docs/githooks) - every hook
  type, its arguments, and exit codes (the spec this forge implements).
- [Pro Git: Git Hooks](https://git-scm.com/book/en/v2/Customizing-Git-Git-Hooks)
  - tutorial introduction to hooks.
- [git-config](https://git-scm.com/docs/git-config) - `core.hooksPath`, the
  key `setup` sets and `restore` undoes.
- [gitattributes](https://git-scm.com/docs/gitattributes) - path exemptions
  such as `docs/** -my-unit`.
- [git-interpret-trailers](https://git-scm.com/docs/git-interpret-trailers) -
  trailer syntax (`Co-Authored-By: Name <email>`).
- [gitleaks](https://github.com/gitleaks/gitleaks) - full secret scanning; a
  literal-marker unit is only a tripwire by comparison.

## tui

`githook-forge tui` opens the interactive unit manager: `space` toggles a
unit, `i` installs, `l` shows logs, `q` quits.

![githook-forge tui unit list](docs/tui.png)

## Quick start

```bash
pip install .                      # or from source: PYTHONPATH=src python3 -m githook_forge
githook-forge install --trust /path/to/emdash     # a unit that runs its own code
githook-forge list
githook-forge doctor
githook-forge restore              # give core.hooksPath its previous value
```

`install` and `setup` point the global `core.hooksPath` at the forge's own folder.
Your previous hooks folder is remembered and stays in the chain. Its files are
never edited.

## What runs, and in what order

1. The repository's own `.git/hooks/<hook>`.
2. The hook in your previous hooks folder. A standalone `emoji` or `emdash` script
   is skipped once a unit of the same name is installed (enabled or disabled).
3. Enabled units, sorted by `(priority, name)`.

The first failure stops the git operation. `pre-push` input is replayed to every
script. Known limit: with only the `emdash` unit installed, a standalone `emoji`
script still calls standalone `emdash` itself.

Automatic merges run `pre-merge-commit`. Git leaves changes made there out of the
merge commit, so if a unit fixes a file the merge stops with the fix staged, and
`git commit` finishes it.

## Layout

```
~/.config/githook_forge/
├── hooks/               # core.hooksPath target: one trampoline per hook type
├── registry.json        # units, states, priorities, pinned sha256
├── units/<name>/        # installed unit code
├── trust/allowed_signers
├── fail_closed          # present only if you turned fail-closed on
└── logs/hooks.jsonl     # one JSON line per dispatch, script and unit run
```

`GITHOOK_FORGE_HOME` and `GITHOOK_FORGE_DIR` override the two locations.

## The standard (schema v1)

A unit is a directory containing `githook_forge.toml`. It is one of two profiles:

- `text-transform`: ships no code. The forge strips or replaces characters itself.
  Installs without review.
- `exec`: runs its own program. Needs `--trust`.

```toml
schema = 1
name = "no-emoji"
version = "1.0.0"
profile = "text-transform"
hooks = ["pre-commit", "commit-msg"]
priority = 100          # lower runs first; ties break by name
mutating = true         # may rewrite staged files or the message

[transform]
mode = "strip"
strip_ranges = [[0x1F300, 0x1FAFF]]
```

See **[SKILLS.md](SKILLS.md)** to write one.

## Commands

```bash
githook-forge install <path | github:owner/repo[@ref] | pypi:name[==version]>
    # --trust  --no-exec  --sandbox  --require-signature
githook-forge update <name> [--trust | --yes]   # shows the change before applying it
githook-forge enable|disable|uninstall <name>
githook-forge set <name> priority <N>                 # lower runs first
githook-forge set <name> hook=<hook> disable|enable    # per-hook off/on, unit stays enabled
githook-forge list [--json]                            # disabled hooks shown as name(off)
githook-forge setup | restore | doctor | hooks-dir
githook-forge log [-n N] [--hook H] [--unit U] [--since 2h] [--json]
githook-forge run <hook> [args...]              # manual dispatch
githook-forge tui                               # space=toggle, i=install, l=logs, q=quit
githook-forge init-unit <dir> [--profile text-transform] [--ci]
githook-forge init-unit <dir> --pattern <pattern> [--hook <hook> ...] \
    [--text TEXT | --text OLD=NEW ...] [--branch NAME] [--message TEXT]
githook-forge init-unit <dir> --preset <preset> [--text TEXT]
githook-forge verify <dir>
githook-forge test <dir | name> [--trust]
githook-forge sign <dir> --key <ssh key>
githook-forge trust <identity> <public key file>
githook-forge config fail-closed on|off
githook-forge config debug on|off          # trace every hook/stage/unit start+finish
githook-forge config diff-debug on|off     # show changed lines inline + full diff in the log
```

Patterns, per hook: `append` and `prefix` on `commit-msg`/`prepare-commit-msg`,
`transform` on `commit-msg`/`pre-commit`/`pre-merge-commit`, `block-text` on
`pre-commit`/`pre-merge-commit`/`commit-msg`, `block-branch` on `pre-push`/`pre-rebase`,
`commit-summary` on `post-commit`, `notify` on the three post-hooks.

`append`, `prefix`, `block-*`, `commit-summary` and `notify` write a small `exec`
unit with one settings block at the top. `transform` writes a `text-transform` unit
instead: literal replacements only, no code, and no `--trust` to install it.
Without `--pattern`, `init-unit` still writes the original `commit-msg` starter.

Leaving the setting out (no `--text`, `--branch` or `--message`) still writes a
valid unit, so `init-unit` prints a `note:` saying it does nothing until the
setting is filled in. Worth heeding for `block-*`: an empty marker protects
nothing, and `verify`/`test` cannot tell the difference.

Repeat `--hook` to serve several hooks from one unit, for example
`--pattern append --hook commit-msg --hook prepare-commit-msg`; the entry reads
`GITHOOK_FORGE_HOOK` to know which hook it is running as. `--preset` is a shortcut
for the four common cases: `append-signature`, `no-wip`, `protect-main` and
`commit-summary`.

With no `@ref`, a `github:` install takes the latest release, or the default branch
if the repository has none.

## Safety

- Each unit's files are pinned by sha256. A changed unit is not run.
- `exec` units get a reduced environment (no API tokens) and a timeout.
- `--sandbox` cuts off the network. On macOS it also limits writes to the repository
  and temp folders. The Linux form (`unshare`) is untested.
- If the forge itself breaks (for example a corrupt registry), it fails open: units
  are skipped with a warning, while your repo and previous hooks still run.
  `config fail-closed on` blocks instead.

None of this makes untrusted code safe. Read a unit before you trust it.

## Known behaviors and bypass matrix

Verified live in a test repo; full writeup and raw proof logs:
[docs/hook-tests.md](docs/hook-tests.md) and
[docs/hook-test-proofs/](docs/hook-test-proofs/).

### What `--no-verify` bypasses

| Operation | Hook | Bypassed by `--no-verify`? |
|-----------|------|----------------------------|
| `git commit` | `pre-commit` | Yes |
| `git commit` | `commit-msg` | Yes |
| `git commit` | `prepare-commit-msg` | **No** - it always runs |
| `git push` | `pre-push` | Yes |

### Merge and rebase corollaries

- A mutating `pre-merge-commit` unit stops an automatic merge: git leaves
  the fix out of the merge commit, so the merge halts with the fix staged
  and `git commit` finishes it (see "What runs, and in what order").
- Finishing a stopped merge with `git commit` does **not** fire
  `post-merge`; that hook only runs when `git merge` itself completes.
- `post-checkout` also fires during `git rebase`; notify-style units
  should guard on context if that matters.

### Client-side hooks are convenience, not enforcement

Every client-side hook, including branch-protection units, can be bypassed
by anyone with local access (`--no-verify` or config edits). Use
server-side hooks for real policy enforcement.

## Tests

```bash
python3 -m pytest tests/
```

The suite self-isolates: the shared `home` fixture redirects `GITHOOK_FORGE_HOME`,
`GITHOOK_FORGE_DIR` and git's global config into a temp dir, so plain `pytest` never
touches your real `~/.git_hooks` or `~/.gitconfig`. New tests that install or
dispatch must use that fixture.

### Manual or smoke testing

Always isolate first. Never run `install` or `setup` by hand outside this procedure.

**1. Snapshot your real hooks and git config** (skip the `cp` if you have no
`~/.git_hooks`):

```bash
SNAP=$(mktemp -d)
cp -Rp ~/.git_hooks "$SNAP/hooks"
git config --global --list > "$SNAP/config"
```

**2. Test inside a subshell**, from the project root. The parentheses matter: the
exports disappear when the subshell ends. Replace the line starting with `:` with
your test commands, which run in an empty scratch repo.

```bash
(
  TMP=$(mktemp -d)
  export GITHOOK_FORGE_HOME="$TMP/home" GITHOOK_FORGE_DIR="$TMP/hooks"
  export GIT_CONFIG_GLOBAL="$TMP/gitconfig" GIT_CONFIG_NOSYSTEM=1
  export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.com
  export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.com
  export PYTHONPATH="$PWD/src"
  git init -q "$TMP/repo"
  cd "$TMP/repo"
  : your test commands, for example python3 -m githook_forge install --trust /path/to/unit
  rm -rf "$TMP"
)
```

**3. Check that nothing changed.** This prints `unchanged`, or shows the difference:

```bash
diff -r -x __pycache__ "$SNAP/hooks" ~/.git_hooks; h=$?
git config --global --list | diff "$SNAP/config" -; c=$?
[ "$h$c" = 00 ] && echo unchanged
```

If hook files differ, copy them back, and delete any file reported as only in
`~/.git_hooks`:

```bash
cp -Rp "$SNAP/hooks/." ~/.git_hooks/
```

If `core.hookspath` differs, set it back to the value saved in the snapshot (if the
snapshot has none, run `git config --global --unset core.hooksPath` instead):

```bash
git config --global core.hooksPath "$(sed -n 's/^core\.hookspath=//p' "$SNAP/config")"
```

