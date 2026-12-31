# Installation Notes: Clean-Slate Machines (No Prior Git Hooks)

## Summary

- **No required prep work.** A machine that has never had git hooks configured is
  the simplest possible install case. Most of the forge's machinery exists to
  preserve and chain *existing* hooks; on a clean machine all of it quietly no-ops.
- What follows is theory for planning an install, not a mandatory checklist.
  Items marked "optional" are nice-to-haves, not requirements.

## Why a Clean Slate Needs Nothing

The forge is designed around preserving existing hooks: it remembers the previous
`core.hooksPath`, chains the old hooks folder, detects standalone `emdash`/`emoji`
scripts, and runs repo-local hooks first. With none of those present:

- **`setup`** points `core.hooksPath` at the forge's trampolines. There is no
  previous value, so the backup config key is never written and there is nothing
  to save or restore.
- **Dispatch stage 1** (the repository's own `.git/hooks/<hook>`): usually absent,
  or only inert `.sample` files, which both git and the forge ignore. The stage
  no-ops.
- **Dispatch stage 2** (the previous hooks folder): does not exist, no-ops.
- **Dispatch stage 3** (units, sorted by `(priority, name)`): the only stage that
  actually runs.
- **Rollback** is trivial: `githook-forge restore` on a clean machine simply
  *unsets* `core.hooksPath`, returning git to its factory behavior. There are no
  snapshots to copy back.

The snapshot procedure in the README ("Manual or smoke testing") exists so a
*test* install never touches real state. On a clean machine there is literally
nothing to lose, so that procedure is optional here.

## Version Floors and Platform

- **Python:** 3.11+ for the forge itself; 3.7+ for standalone `detect_*.py`
  scanners shipped by units such as `emdash` and `emoji`.
- **Git:** the forge uses old, stable plumbing (`git cat-file --batch`,
  `git ls-files --stage -z`, `git rev-parse --git-common-dir`). The `emdash`
  README reports testing on Git 2.34.1. A quick `git --version` check is
  sufficient due diligence.
- **Platform:** unit hooks are POSIX `sh`; macOS, Linux, and FreeBSD are fine.
  Native Windows is not supported in v0.1.0 — see [windows.md](windows.md).
  WSL works out of the box.

## Optional Nice-to-Haves

1. **Read before `--trust`.** `exec` units run their own code on your machine
   with a reduced environment and a timeout. The only real prep is reviewing the
   unit's code first. `text-transform` units ship no code and need no `--trust`.
2. **Know the escape hatches before you need them:**
   - `git commit --no-verify` bypasses all hooks for one commit.
   - `githook-forge disable <unit>` turns a unit off; its files stay installed.
   - `githook-forge restore` reverts `core.hooksPath`; `uninstall <unit>` removes
     a unit entirely.
3. **Decide fail-open vs fail-closed.** The default is *fail-open*: if the forge
   itself breaks (for example a corrupt registry), units are skipped with a
   warning and commits proceed **uncleaned**. On a clean machine with no other
   hooks, that is the one silent-failure mode worth considering.
   `githook-forge config fail-closed on` makes a broken forge block commits
   instead. The default is reasonable while evaluating.
4. **Optional smoke test.** The README's subshell procedure (env overrides for
   `GITHOOK_FORGE_HOME`, `GITHOOK_FORGE_DIR`, `GIT_CONFIG_GLOBAL`, plus a scratch
   repo) lets you watch a full dispatch without touching real config. On a clean
   machine this is a nice-to-have, not a safety requirement.
5. **Git identity.** `user.name` / `user.email` must be configured for commits in
   general. This is ordinary git prep, not hook-specific.

## What You Do NOT Need

- No snapshots or backups of hooks or git config (nothing exists to back up).
- No per-repository installation; one global install covers all current and
  future repos.
- No manual chaining setup; with no prior hooks there is nothing to chain.
- No conflict resolution with repo-local hooks; real ones (Husky, linters) would
  run first anyway, and `.sample` files are inert.

## Clean-Machine Quick Start

```bash
python3 --version        # need >= 3.11
git --version
pip install .            # or an isolated venv; see README
githook-forge setup
githook-forge install --trust /path/to/emdash
githook-forge install --trust /path/to/emoji
githook-forge list
githook-forge doctor
```

To undo everything later:

```bash
githook-forge uninstall emdash
githook-forge uninstall emoji
githook-forge restore    # on a clean machine: unsets core.hooksPath
```

## Backout: Returning to No Git Hooks

Disabling units (`githook-forge disable <name>`) only pauses them — the
forge still owns `core.hooksPath` and every commit still dispatches through
it. To return a machine to factory git with no hooks at all:

```bash
# 1. Remove every installed unit (`githook-forge list` shows yours)
githook-forge uninstall <name>     # repeat once per unit

# 2. Undo core.hooksPath: restores the previous value if one was saved,
#    otherwise UNSETS it (clean-slate machines)
githook-forge restore

# 3. Remove the forge's own files (trampolines, registry, logs, debug markers)
rm -rf ~/.config/githook_forge

# 4. Remove the CLI (adjust for your install method; venv + symlink shown)
rm ~/.local/bin/githook-forge
rm -rf ~/.local/share/githook-forge

# 5. Verify
git config --global --list | grep -iE 'hook|forge'   # expect: empty
ls ~/.config/githook_forge                             # expect: no such directory
```

Notes:

- The forge never edits repo-local `.git/hooks` or the previous hooks
  folder, so a restored setup works immediately and no repo cleanup is
  needed.
- Debug flags (`debug`, `diff-debug`, `fail-closed`) are marker files inside
  `~/.config/githook_forge`, removed by step 3 — they are not git config
  keys.
- If a `githookforge.hooksPathBackup` key exists, `restore` clears it;
  manual fallback: `git config --global --unset githookforge.hooksPathBackup`.
- Unit source directories are the user's own files; removing them is
  optional and separate from the hooks backout.
- Already-made commits keep their cleaned messages; the backout stops future
  hook behavior, it does not rewrite history.

