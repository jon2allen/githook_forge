# Git Hooks Tutorial: What Each Hook Can Do

Git hooks are scripts that Git runs automatically at key moments in your workflow.
Instead of remembering to run checks, add trailers, or refresh dependencies by hand,
hooks turn repository hygiene into automatic muscle memory.

This guide covers **8 of the 9 hooks supported by `githook-forge`** (the ninth, `pre-merge-commit`, is noted under `pre-commit`), organized around
what you can *do* with each one: enforcing standards, making day-to-day repo
management easier, leaving audit markers, and a few novel ideas.

---

## The Lifecycle at a Glance

| Hook | When it runs | Can block? | Can mutate? | Best for |
|---|---|---|---|---|
| `pre-commit` | Before a commit is created | Yes | Staged files | Content checks, hygiene, secret scanning |
| `prepare-commit-msg` | Before the commit editor opens | Yes | Message file | Pre-filling templates, branch/ticket prefixes |
| `commit-msg` | After you save the commit message | Yes | Message file | Message standards, trailers, provenance markers |
| `post-commit` | Right after a commit lands | No | No (read-only) | Notifications, local logs, lightweight triggers |
| `pre-rebase` | Before a rebase starts | Yes | No | Protecting shared branches from history rewrites |
| `post-checkout` | After switching branches or checking out files | No | Working tree | Env/cache refreshes, branch-switch reminders |
| `post-merge` | After `git merge` or `git pull` | No | Working tree | Dependency/migration reminders, cleanup |
| `pre-push` | Before refs are sent to a remote | Yes | No | Heavy tests, branch protection, release guards |

> **Rule of thumb:** Put *fast* checks (milliseconds) in `pre-commit` and `commit-msg`,
> *reminders and workspace upkeep* in `post-checkout` and `post-merge`, and *slow or
> high-stakes gates* (test suites, security scans, branch rules) in `pre-push`.

---

## 1. `pre-commit` - Gatekeeper for What Enters History

**Fires:** right before Git snapshots the staging area into a commit.  
**Input:** staged file paths (in `githook-forge`, NUL-delimited on stdin, deletions excluded).

> **Merges skip this hook.** An automatic merge commit runs `pre-merge-commit`
> instead, so add that hook type too if the check must see what a merge brings in.
> Git leaves changes made there out of the merge commit, so it can only reject, or
> fix, stage and stop for a `git commit`.

### Enforce standards
- **Block secrets and debug leftovers:** reject staged files containing API keys,
  private key headers, `pdb.set_trace()`, `console.log`, or `DO NOT COMMIT`.
- **Content hygiene:** strip or reject unwanted Unicode (e.g., em-dashes, emoji,
  smart quotes, zero-width characters, trailing whitespace, CRLF line endings).
- **File size and type guards:** block accidentally staged binaries, `.env` files,
  or multi-megabyte data dumps before they bloat `.git`.
- **Fast linters & formatters:** run syntax checks (`py_compile`, `json.tool`,
  `yamllint`, `ruff`) on *only* the staged files.

### Make repo management easier
- **Auto-sort or normalize generated files:** keep `.gitignore`, `CODEOWNERS`, or
  manifest tables sorted so merge conflicts stay rare.
- **Lockfile consistency:** verify that if `pyproject.toml` or `package.json` is
  staged, its corresponding lockfile is also updated.

### Leave markers
- **Header / license stamping:** ensure new source files include a required
  copyright or SPDX license header (`SPDX-License-Identifier: MIT`).
- **Auto-updated checksums or TOCs:** refresh a table of contents in `README.md`
  or a schema hash file whenever the source file changes.

### Novel ideas
- **Docs-drift nudge:** if you stage changes in `src/api/`, warn (or block) unless
  `docs/api.md` or a test file was touched too.
- **Complexity budget:** flag newly added functions over N lines so giant
  functions get split *before* code review.

---

## 2. `prepare-commit-msg` - Smart Commit Templates

**Fires:** after Git prepares the default commit message, *before* your editor opens.  
**Input:** `argv[1]` = message file; `argv[2]` = source (`message`, `template`, `merge`, `squash`, `commit`).

### Enforce standards
- **Consistent ticket linking:** extract an issue ID from the branch name
  (`feat/PROJ-412-login` → `PROJ-412: `) and pre-fill it so you never forget.
- **Structured templates by branch type:** load a different checklist for `fix/`
  branches (root cause + regression test) vs `feat/` branches (user impact + docs).

### Make repo management easier
- **Auto-populate changed-area hints:** insert a commented-out summary of touched
  directories or breaking-change markers into the editor buffer to help write a
  clearer message.

### Leave markers
- **Pre-fill trailers:** insert `Co-authored-by:`, `Ticket:`, or `Area:` lines
  ready for you to confirm or edit before saving.

### Novel ideas
- **Diff-stats cheat sheet:** append `# Files: 3 (+42 / -11)` as a comment in the
  editor so you can see commit scope while writing the summary. Add it only when
  the editor will open: with `git commit -m`, `#` lines stay in the message.

> **Keep empty messages empty.** Any non-comment text a hook adds means that
> saving an empty message no longer aborts the commit.

---

## 3. `commit-msg` - Standards & Provenance on Commit History

**Fires:** after you finish writing the commit message, before the commit is finalized.  
**Input:** `argv[1]` = path to the commit message file (editable in place).

### Enforce standards
- **Conventional Commits:** require prefixes like `feat:`, `fix:`, `docs:`,
  `refactor:` so changelogs and semver bumps can be automated later.
- **Message readability:** enforce a 50–72 char subject line, a blank line before
  the body, and reject empty or WIP-only messages (`wip`, `asdf`, `fix`).
- **Clean prose:** strip emoji or non-ASCII dashes from commit logs so `git log`
  stays clean in terminals and release notes.

### Leave markers that show changes & provenance
- **Authorship / attribution trailers:** idempotently append structured trailers
  such as `created by user@example.com`, `Signed-off-by:`, or `AI-Assisted: yes`.
- **Change-category tags:** tag commits touching sensitive paths (`migrations/`,
  `auth/`, `infra/`) with a trailer like `Risk: schema-change` so release
  managers can grep `git log --grep="Risk:"` before deploying.
- **Environment stamp:** append the active toolchain or target version (e.g.,
  `Tested-With: python-3.12`) for reproducible audits.

### Novel ideas
- **Auto-link PR/issue references:** turn shorthand `#123` or `BUG-42` into full
  tracker URLs in a trailer block at the bottom of the commit.

---

## 4. `post-commit` - Lightweight Reactions After a Commit

**Fires:** immediately after a commit is recorded. Cannot abort the commit.  
**Input:** none (inspect `HEAD` with `git log -1` or `git show --stat`).

### Make repo management easier
- **Readable commit receipt:** print the short hash, branch, and file count so
  every commit gives clean confirmation.
- **Local work log:** append a one-line timestamped entry to a personal daily
  standup journal (`~/.local/share/devlog/YYYY-MM-DD.md`).

### Leave markers
- **Local audit / metrics log:** record commit metadata (files touched, lines
  added/removed, time of day) to a local JSONL file for personal retrospectives.

### Novel ideas
- **Backup mirror:** asynchronously push a backup ref to a private local/NAS
  remote so work-in-progress commits are never lost on a laptop failure.
- **Sound or desktop notification:** subtle chime or notification when a long
  pre-commit + commit cycle finishes.

---

## 5. `pre-rebase` - Guardrails Against History Accidents

**Fires:** before `git rebase` begins.  
**Input:** `argv[1]` = upstream branch; `argv[2]` = branch being rebased (omitted if current `HEAD`).

### Enforce standards
- **Protect shared branches:** block rebasing `main`, `master`, or `release/*`
  branches to prevent force-push disasters for teammates.
- **Protect already-pushed commits:** warn or block if the branch has commits
  already published to `origin` and isn't a personal `wip/` or `feat/` branch.

### Make repo management easier
- **Dirty-stash reminder:** warn if you have stashed entries that might conflict
  after history is rewritten.

### Novel ideas
- **Auto-snapshot before rebase:** create a lightweight local tag or ref
  (`refs/rebase-backups/<branch>-<timestamp>`) before allowing the rebase, giving
  you an instant one-command undo even simpler than digging through `git reflog`.

---

## 6. `post-checkout` - Keep Your Working Tree in Sync on Branch Switches

**Fires:** after `git checkout` or `git switch`.  
**Input:** `argv[1]` = previous `HEAD`, `argv[2]` = new `HEAD`, `argv[3]` = `1` for branch checkout, `0` for file checkout.

### Make repo management easier
- **Dependency & env drift notices:** diff `prev_head..new_head` and print a
  banner if `pyproject.toml`, `package-lock.json`, `Dockerfile`, or `.env.example`
  changed.
- **Clean stale artifacts:** remove orphaned `.pyc` files or empty directories
  left behind when switching between branches with different module layouts.
- **Re-index tags / ctags:** regenerate editor symbol tables in the background.

### Novel ideas
- **Branch context banner:** when switching onto a branch, print its last commit
  message and any open `TODO`s you left on that branch so you regain context
  instantly.
- **Environment safety warning:** if switching to a `prod` or `release/*` branch,
  print a bright warning in the terminal so you don't accidentally run dev
  commands against production configs.

---

## 7. `post-merge` - Post-Pull Upkeep

**Fires:** after a successful `git merge` or `git pull`.  
**Input:** `argv[1]` = `1` if squash merge, `0` otherwise.

### Make repo management easier
- **Install reminders:** check `git diff-tree -r --name-only ORIG_HEAD HEAD` and
  alert when lockfiles, database migrations, or submodule pointers changed.
- **Permissions restore:** re-apply `chmod +x` to helper scripts if a merge from
  another OS altered file modes.

### Leave markers
- **Local merge log:** note when `main` was last synced into your feature branch.

### Novel ideas
- **"What's new" digest:** print a compact 5-line summary of merged commit
  subjects grouped by author or directory so you immediately see what teammates
  changed after a `git pull`.

---

## 8. `pre-push` - The Final Quality Gate

**Fires:** before `git push` transfers objects to a remote.  
**Input:** `argv[1]` = remote name, `argv[2]` = remote URL; stdin = `<local_ref> <local_oid> <remote_ref> <remote_oid>` lines.

### Enforce standards
- **Block direct pushes to protected branches:** reject pushes targeting
  `refs/heads/main` or `refs/heads/release/*` so all changes go through PRs.
- **Run the test suite:** execute `pytest`, `go test`, or typecheckers once
  before code leaves your machine (too slow for `pre-commit`, ideal for `pre-push`).
- **Block WIP commits:** scan commits in `remote_oid..local_oid` and reject the
  push if any commit message starts with `WIP`, `fixup!`, or `squash!`.
- **Signed-commit enforcement:** verify every outgoing commit has a valid GPG/SSH
  signature before pushing to a repo that requires signed history.

### Make repo management easier
- **Version / tag sanity check:** when pushing a `vX.Y.Z` tag, verify it matches
  the version in `pyproject.toml` or `githook_forge.toml` before publishing.

### Novel ideas
- **Friday-evening / late-night production guard:** if pushing to a deploy branch
  outside working hours, prompt for explicit confirmation (or require an env var
  like `ALLOW_LATE_PUSH=1`).
- **Bundle size / binary regression check:** compare build artifact size against
  the last tag and warn if it jumped unexpectedly.

---

## Design Principles for Good Hooks

1. **Fast by default.** A `pre-commit` hook that takes 10 seconds trains people to
   pass `--no-verify`. Keep commit-time hooks under ~1 second; move heavier checks
   to `pre-push`.
2. **Idempotent.** Running the same hook twice on the same file or commit message
   should produce the exact same result (no duplicate trailers, no oscillating edits).
3. **Never silently clobber unstaged work.** If a `pre-commit` hook mutates files,
   avoid blindly re-staging files that have partial/unstaged edits.
4. **Clear failure messages.** Whenever a hook returns non-zero, print *what*
   failed, *which file/line* triggered it, and *how to fix it* to stderr.
5. **Composable.** Under `githook-forge`, multiple units share one hook in
   `(priority, name)` order - don't assume your unit runs first or last, and
   respect `GITHOOK_FORGE_CHAIN` to avoid recursion.

To build and install any of these as a `githook-forge` unit, see
[SKILLS.md](../SKILLS.md).

