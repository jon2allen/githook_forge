# Program Management Review - githook-forge

- **Project:** `githook-forge` (import package `githook_forge`, CLI `githook-forge`)
- **Version:** 0.1.0
- **Date:** 2026-12-30
- **Status:** design implemented locally (section 9), tests green; not yet a git repo, nothing published

---

## 1. Background and motivation

Two existing in-house projects - `emdash` and `emoji` - each implement a portable
global git hook pair (`pre-commit` + `commit-msg`) that auto-cleans content
(Unicode dash variants; emoji clusters) with chaining to repo-local hooks,
fail-closed blocking, and `.gitattributes` exemptions. They interoperate by
filename convention (`pre-commit-emdash`, `commit-msg-legacy`, `.disabled`
backups) and by hand-maintained setup scripts.

A PyPI survey (pre-commit, prek, githooks/gabyx, autohooks, python-githooks,
cpthook, githooklib, hooklib, lefthook, husky, sanger/global-git-hooks) showed no
package combining: global single-`core.hooksPath` deployment + registry-managed
units + defined chaining convention + execution logs + management TUI + remote
installs from GitHub. Closest: `cpthook` (global model), `githooklib` (local-hook
chaining), `githooks`/`autohooks` (repo-scoped Python managers).

**githook-forge** is the evolutionary step beyond those two projects. They are its
first units, others can join, and each stays in its own repo and keeps working
standalone (section 5b).

## 2. Objectives

1. Single dispatcher per hook type in one `core.hooksPath` dir; git itself unchanged.
2. Units installed from local paths, `github:owner/repo[@ref]` or `pypi:name`, registered in a
   JSON registry with pinned sha256, enable/disable without removal.
3. Deterministic chaining: `(priority, name)` order; exit 0 continue, 1/2 abort
   (unless `continue_on_error`); NUL-delimited staged paths on `pre-commit`
   stdin; message file as `commit-msg` argv[1]; mutating fixes re-staged.
4. Every dispatch and unit run appended to a JSONL execution log.
5. Curses TUI (zero extra deps) to manage units and tail logs.
6. All Python, stdlib-only core (tomllib, json, curses), Python >= 3.11.

## 3. Scope

**Built:** everything in sections 5 to 5d, plus install from a path, GitHub or PyPI,
update, SSH signatures, sandbox opt-in, authoring tools, CLI and curses TUI.

**Out of scope:** Windows; per-repo installs; auto-update; a `textual` TUI; an
unprivileged-user sandbox layer; minisign/cosign (SSH signatures are used instead).

## 4. Architecture (as built)

```
~/.config/githook_forge/
├── hooks/               # core.hooksPath target (trampolines, one per hook type)
├── registry.json        # schema, units{name: record}
├── units/<name>/        # githook_forge.toml + files
├── trust/allowed_signers
└── logs/hooks.jsonl     # {ts, event, hook, unit, exit, duration_ms, ...}
```

- `manifest.py`, `registry.py` - schema v1, strict validation; atomic JSON registry
- `dispatcher.py`, `legacy.py` - the three-stage chain (5c)
- `transform.py`, `sandbox.py` - the two profiles (5a)
- `installer.py`, `sources.py`, `trust.py` - fetch, pin, sign, set up, restore, update
- `conformance.py`, `cli.py`, `tui.py`, `execlog.py` - tools and logging

## 5. Interfaces and conventions (the contract units must satisfy)

| Aspect | Convention |
|---|---|
| Manifest | `githook_forge.toml`, `schema = 1`: name, version X.Y.Z, profile, hooks[], priority, mutating, continue_on_error, entry or [transform], timeout |
| Hook types | pre-commit, pre-merge-commit, commit-msg, prepare-commit-msg, pre-push, post-commit, post-merge, post-checkout, pre-rebase |
| Order | repo-local hook, previous hooks folder, then units by `(priority, name)` |
| pre-commit I/O | stdin = NUL-delimited staged paths (deletions excluded); mutating units' fixes staged when safe |
| commit-msg I/O | argv[1] = message file; mutating units edit in place |
| pre-push stdin | buffered and replayed to every script and unit |
| Exit codes | 0 continue; 1 block; 2 internal error (block unless unit `continue_on_error`) |
| Loop guard | env `GITHOOK_FORGE_CHAIN=<hook>`; re-entrant dispatch exits 0 |
| Env for exec units | reduced environment plus `GITHOOK_FORGE_HOOK`, `_UNIT`, `_CHAIN` |
| Trust | sha256 of unit tree pinned at install and checked before each run |

## 5a. Trust and validation model (3rd-party units)

Arbitrary unit code cannot be made provably safe by inspection; the design therefore
splits units into two **profiles**:

| | `text-transform` | `exec` |
|---|---|---|
| Ships code? | No - declarative `[transform]` block only | Yes - `entry` subprocess |
| Executed by | the forge engine, in-process, on the text only | user's OS, sandboxed |
| Worst case | mangled text (recoverable from git); DoS bounded by `max_input_bytes`; no regexes | arbitrary code execution - mitigated, never eliminated |
| Install | normal | requires `--trust`; sha256 pinned; optional SSH signature check; static scan flags `subprocess`/`socket`/`eval`/`ctypes` as a review aid only |

Sandbox layers for `exec` (all logged to the JSONL log): no network
macOS: `sandbox-exec` (no network, no writes outside the repo/tmp). Linux: `bwrap`
(read-only root, writable repo only, no network) when available; fallback
`unshare --net` blocks the network only, filesystem stays writable. Plus rlimits
(CPU/mem), scrubbed env, wall-clock timeout, unprivileged user.

**As built:** timeout, CPU limit and a reduced environment always apply. No-network
(and on macOS, limited writes) is opt-in with `--sandbox`; the Linux form is
untested. There is no memory limit and no unprivileged user.

**Pattern adherence** is enforced by: schema-v1 manifest validation, `githook-forge
verify` (schema + profile rules: `text-transform` forbids `entry`, `exec` requires
it), and a `githook-forge test <unit>` conformance suite that feeds fixture inputs
and checks exit codes, idempotency and the `mutating` promise. Unit repos get a CI template
via `githook-forge init-unit --ci`. An optional curated allowlist marks units
`verified`; direct GitHub installs are allowed but marked `unverified`.

**Unit authoring guide:** `SKILLS.md` at the repo root documents the manifest,
both profiles, the hook I/O protocols, the chaining/exit-code convention, local
testing, and publishing/trust steps for 3rd-party authors.

## 5b. Dual-mode support: standalone and unit (implemented locally)

`github.com/jon2allen/emoji` and `github.com/jon2allen/emdash` must work both ways
from the same scripts.

| | Standalone (today) | Under githook-forge |
|---|---|---|
| Installed by | the repo's `setup.sh` | `githook-forge install github:jon2allen/<repo>` |
| Order | emoji calls emdash first | `priority` (emdash 90, emoji 100) |
| Repo-local hooks | each script calls them | dispatcher calls them once |
| Hooks folder | `~/.git_hooks` | `~/.config/githook_forge/hooks` |

**Added to each unit repo** (`githook_forge.toml` and `forge-entry.sh`, executable):

```toml
schema = 1
name = "emoji"
version = "1.1.0"
hooks = ["pre-commit", "pre-merge-commit", "commit-msg"]
priority = 100
mutating = false        # the script stages its own fixes
entry = "forge-entry.sh"
```

```sh
#!/bin/sh
case "$GITHOOK_FORGE_HOOK" in
    pre-merge-commit) hook=pre-commit ;;
    *) hook=$GITHOOK_FORGE_HOOK ;;
esac
exec "$(cd "$(dirname "$0")" && pwd)/$hook" "$@"
```

`mutating = false` is required: `true` would make the dispatcher re-stage whole
files and defeat the scripts' protection for unstaged edits.

**Done**

1. The dispatcher runs repo-local hooks once and sets the guard variables.
2. Both repos' hooks look for `detect_*.py` in their own folder first.
3. Trampolines live in the forge's own folder, leaving `~/.git_hooks` untouched.
4. The installer leaves out `.git` and git-ignored files and records the commit id.

Both units also declare `pre-merge-commit`, which runs the pre-commit cleaner.
Each repo has a tag-versus-manifest check in `.github/workflows/`.

**Further units** follow the same layout: their own repo and a manifest.

### Releases

Units are distributed as GitHub releases. `emoji` and `emdash` each have a `v1.0.0`
tag (standalone only). **Still to do:** commit the dual-mode changes, tag `v1.1.0`
in each and publish the releases. Until then, install them from a local path.
With no `@ref` the forge installs the latest release, or the default branch if
there is none.

## 5c. Coexistence: solo install first, forge on top (implemented)

1. `setup`/`install` save an existing global `core.hooksPath` under
   `githookforge.hooksPathBackup` (the standalone `setup.sh` uses
   `core.hooksPathBackup`, so they do not clobber each other) and point
   `core.hooksPath` at the forge's folder. `restore` reverses it.
2. Chain order: repo-local hook, then the saved folder, then units.
3. A standalone cleaner in the saved folder is skipped only when a unit of the same
   name is installed and trusted, enabled or disabled. Its sibling hooks are then run by the
   forge under the same rule.
   - Known limitation: with only the `emdash` unit installed, the solo `emoji` hook
     still calls solo `emdash`.
4. `pre-push` input is buffered and replayed.
5. Rerunning a solo `setup.sh` switches back; `doctor` reports the mode.
6. Automatic merges: git drops changes made in `pre-merge-commit` (checked with git
   2.50.1), so the forge stops the merge with fixes staged and `git commit` finishes it.

## 5d. Code review findings (all addressed)

| Finding | Resolution |
|---|---|
| Default hooks dir could overwrite the solo hooks | Own folder; refuses to overwrite any hook it did not write |
| Changing `core.hooksPath` turned off solo and repo-local hooks | Both are chain stages |
| Mutating units could commit unstaged changes | Such changes are undone and the commit rejected |
| Corrupt registry crashed despite fail-open | Fail mode stored outside the registry |
| Deletion-only commits skipped everything | The chain always runs |
| `entry` could escape the unit dir | Must resolve inside it; outward symlinks refused |
| Trampolines used any `python3` | The installing Python is written in |
| No way back after uninstall | `restore` |
| `pre-push` input not replayed | Replayed |
| Merges skipped content checks | `pre-merge-commit` supported |

## 6. Verification to date

- 52 pytest tests, isolated from the real hooks and git config (macOS, Python 3.11,
  git 2.50.1).
- The `emoji` and `emdash` test suites pass with the dual-mode changes (108 and 72).
- End to end in a fake home with the real scripts: solo only, one unit, both units,
  disabled, partial staging, merge, `restore`, and switching back to solo.
- Also run: the TUI in a pseudo-terminal, a packaged install, a sandboxed `emoji`
  unit, and a live GitHub fetch of `emoji` (correctly refused: the published
  version has no manifest yet).
- **Not tested:** Linux, the `unshare` sandbox, a real PyPI download, other Python
  versions, and the CI workflows.

## 7. Risks and mitigations

| Risk | Severity | Mitigation |
|---|---|---|
| Name confusion with existing `githooks` package | Medium | Distinct name `githook-forge` |
| Remote units are arbitrary code executed on commit | High | `--trust`, sha256 pin, optional signatures and sandbox; review is still required |
| Forge itself fails (python missing, registry corrupt) | Medium | Fail-open by default with a warning; repo and previous hooks still run; `fail-closed` switch |
| Mutating units corrupt staged content | Medium | Unsafe changes undone; conformance checks idempotency |
| Path edge cases (newlines in filenames) | Low | NUL-delimited end to end |
| Global hooksPath clobbered by install | Low | Saved under its own key, chained, restorable |

## 8. Decisions

The recommendations were adopted: global-only; fail-open by default with a switch
outside the registry; `git clone` for GitHub; stdlib `curses`; MIT license.

## 9. Roadmap

| Stage | Items | State |
|---|---|---|
| v0.1.0 | safe hooks folder, backup key, review fixes | done |
| v0.2.0 | chain stages, stdin replay, `text-transform`, `verify`/`test`, dual-mode units | done |
| v0.3.0 | `--trust`, drift check, reduced env, timeout, `log --since`, TUI install, sandbox opt-in | done |
| v0.4.0 | signature verification, PyPI source | done (SSH signatures); textual TUI not planned |
| v0.5.0 | `init-unit --pattern` (append, prefix, transform, block-text, block-branch, commit-summary, notify), multi-hook units, presets, empty-message check for `prepare-commit-msg` | done |
| v0.6.0 | declarative `[[transform.steps]]` pipeline | evaluated, not planned yet |
| Release | `git init`, commit, push; publish `emoji`/`emdash` v1.1.0 | **waiting for approval** |

All stages ship together as 0.1.0 until the first release.

## 10. Recommendation

Review the local changes, then commit and publish. Try it on one machine with one
unit before relying on it: `githook-forge restore` undoes it.
