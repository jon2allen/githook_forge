# Template-based unit scaffolding: proposal

## Status

This is a design proposal, not an implementation. It expands `init-unit` beyond the
current commit-message example so common hooks can be created by editing a small,
clearly marked settings block instead of writing a hook from scratch.

It has been checked against the v0.1.0 code in this repository: the "current state"
facts below were confirmed by running the CLI, and anything that depends on code
that does not exist yet is marked **verify while coding**. Those items are left
open on purpose; they get settled by writing the template, running `verify`, `test`
and a scratch-repo commit, and then folding the result back into this file.

## Implemented

Phase 0 and Phase 1 are in the tree: `src/githook_forge/templates.py` renders the
patterns, `conformance.init_unit` writes them, and `tests/test_templates.py` pins
the behaviour.

| Command | Writes |
|---|---|
| `init-unit DIR` | the unchanged `exec` `commit-msg` starter, byte for byte |
| `init-unit DIR --profile text-transform` | the unchanged no-code starter |
| `init-unit DIR --pattern append [--text TEXT]` | `exec`, on `commit-msg` or `prepare-commit-msg` |
| `init-unit DIR --pattern prefix [--text TEXT]` | `exec`, on `commit-msg` or `prepare-commit-msg` |
| `init-unit DIR --pattern transform [--text OLD=NEW ...]` | `text-transform`, on `commit-msg`, `pre-commit` or `pre-merge-commit` |
| `init-unit DIR --pattern block-text --text MARKER` | `exec`, on `pre-commit`, `pre-merge-commit` or `commit-msg` |
| `init-unit DIR --pattern block-branch --branch NAME ...` | `exec`, on `pre-push` or `pre-rebase` |
| `init-unit DIR --pattern commit-summary` | `exec`, on `post-commit` |
| `init-unit DIR --pattern notify --message TEXT` | `exec`, on `post-commit`, `post-merge` or `post-checkout` |

Choices the code settled, which this document now assumes:

- `--hook` defaults to `commit-msg` for every pattern, and repeating it serves several
  hooks from one unit: the entry reads `GITHOOK_FORGE_HOOK` to know which hook it is
  running as. `--hook` without `--pattern`/`--preset`, an unsupported hook, and a
  contradictory `--profile` each fail with a message that names what is supported,
  before anything is written.
- `--preset` fills in a whole pattern: `append-signature`, `no-wip`, `protect-main`,
  `commit-summary`. Options the preset accepts can still be overridden, and
  `--preset` cannot be combined with `--pattern`, `--hook` or `--profile`.
- `--text` must not be empty. It is accepted once (multiline included) for
  `append`/`prefix`, and repeated as `OLD=NEW` for `transform`.
- Omitting `--text` leaves `TEXT = ""` and the unit does nothing, so a scaffold can
  be installed before it is configured. `transform` instead writes the marked
  example pair `"-" = "-"`, because `verify` rejects a unit that matches nothing.
- `append` exposes `TEXT` and `BLANK_LINES_BEFORE = 1`; `prefix` exposes `TEXT` and
  `SOURCES`, which is `("message", "commit")` on `prepare-commit-msg` and `()` on
  `commit-msg`.
- Emptiness is decided from the message above git's comments, so a commented-only
  editor buffer still counts as empty.
- The conformance runner now runs the empty-message check for
  `prepare-commit-msg` as well.
- Blockers are `mutating = false`; post-hooks are `mutating = false` with
  `continue_on_error = true`, and they always exit 0. `commit-summary` takes no
  option at all; `notify` takes `--message`; `--branch` is repeatable.
- Each pattern accepts exactly one option family. Passing `--text` to
  `commit-summary` or `--branch` to `notify` fails with "takes X, not Y" instead of
  being ignored.
- An unconfigured pattern is inert rather than broken: empty `TEXT`, `MARKER`,
  `BRANCHES` or `MESSAGE` means "do nothing", so a scaffold can be installed and
  filled in later. `transform` is the exception, because an empty map fails
  `verify`.
- Because `verify` and `test` cannot tell an inert unit from a working one (a no-op
  passes both), `init-unit` prints a `note:` naming the empty setting, the effect
  ("does nothing", "blocks nothing", "protects nothing", "prints nothing") and the
  flag that fills it. This covers the author; someone installing a fetched unit is
  still on their own, which is the remaining gap in "Still open".

The companion walkthrough `adding_signature.md` is the hand-edited version of the
`append` template and is accurate for v0.1.0; now that the generator exists it
should become a walkthrough of `init-unit signature --pattern append --text
"Crafted by Jon Allen"` rather than a copied script.

## Current state

- `init-unit --profile exec` currently creates a `commit-msg` example that blocks
  messages containing `WIP`. Running it with no new flags must keep producing that
  exact unit; `tests/test_forge_features.py` and several documented workflows
  depend on it.
- The `text-transform` profile supports code-free stripping, spacing, and mapping,
  but does not provide general prefix or append operations.
- Mapping is already enough for literal replacement of both the message and staged
  file text: a `text-transform` unit with only `replace_map` passes `verify` and
  `test` for `commit-msg` and `pre-commit`. No code and no `--trust` are needed for
  the "transform" families, only the settings block.
- The conformance runner already exercises all nine supported hook types. Its
  empty-message check, however, only runs for `commit-msg`; the same mistake in a
  `prepare-commit-msg` unit passes `test` today.
- Multi-hook units already work at runtime: the dispatcher runs the entry once per
  hook with `GITHOOK_FORGE_HOOK` set. Only the generator is missing that ability.
- `SKILLS.md` §5 already hand-maintains eight of these patterns as copy-paste
  examples (and has no `pre-merge-commit` one). Generated templates would become a
  second copy of that code.
- Advanced units can already implement arbitrary behavior through the `exec`
  profile.

## Goals

1. Make common units usable after editing only a marked user-settings block.
2. Support the three common message patterns:
   - **Prefix:** add text at the beginning.
   - **Append:** add text at the end, normally after one blank line.
   - **Transform:** replace or remove text inside the existing message.
3. Support additional hook types with templates appropriate to their inputs and
   safety rules.
4. Generate a correct manifest, executable entry point, and explanatory comments.
5. Optionally accept `--text` so the simplest units require no file editing.
6. Preserve the ability to dig into the generated code for advanced behavior.
7. Pick the least powerful profile that can express the pattern, so units that are
   pure literal replacement ship no code and need no `--trust`.
8. Change nothing for callers that pass none of the new flags.

## Non-goals

- Replacing arbitrary Python or shell hook implementations.
- Forcing every pattern to work with every hook, or with both profiles.
- Reimplementing every complex Unicode transformation in a beginner template.
- Making simple literal replacement equivalent to full multi-codepoint emoji
  cluster processing.

## Proposed command line

```bash
githook-forge init-unit NAME --pattern PATTERN [--hook HOOK]... [--preset PRESET] [--text TEXT]...
```

`--hook` defaults to `commit-msg`, `--profile` is inferred from the pattern, and an
explicit `--profile` that the pattern cannot use is an error rather than a silently
ignored flag. `--text` is one value for `append`/`prefix` and repeated
`--text OLD=NEW` for `transform`; leaving it out produces a unit that does nothing
(append/prefix) or a marked example pair (transform).

Examples:

```bash
# Append a final commit-message trailer (exec: the only way to add text today).
githook-forge init-unit signature \
  --hook commit-msg --pattern append \
  --text "Crafted by Jon Allen"

# Prefix the message the user is about to edit.
githook-forge init-unit message-prefix \
  --hook prepare-commit-msg --pattern prefix

# Replace literal strings: no code, so no --trust.
githook-forge init-unit message-cleaner \
  --hook commit-msg --pattern transform

# A message transform with literal pairs.
githook-forge init-unit message-cleaner \
  --pattern transform --text "WIP=draft" --text "TODO="
```

The last three pattern families in the coverage table - `block-text`,
`block-branch`, `commit-summary`, `notify` - are Phase 2 and are not on the command
line yet:

```bash
githook-forge init-unit no-wip --hook pre-commit --pattern block-text --text WIP
githook-forge init-unit protect-main --hook pre-push --pattern block-branch --branch main
```

Initially, generate one hook per unit to keep the templates small. Repeated
`--hook` options can be added later; the runtime already dispatches a multi-hook
unit correctly, so this is a generator change only.

Invalid combinations fail before anything is written, and say what is supported.
The shipped wording is:

```text
error: --pattern append is not supported for pre-push. Supported hooks:
commit-msg, prepare-commit-msg. Choose a hook-compatible pattern.
error: --pattern transform generates a text-transform unit, not exec. Drop
--profile (or pass --profile text-transform).
error: --hook needs --pattern, e.g. --pattern append
error: --text must not be empty; leave the flag out to get an empty setting
error: --pattern transform takes --text OLD=NEW, got 'nopair'
```

## Hook and pattern coverage

| Hook | Input provided | Suggested starter patterns |
|---|---|---|
| `pre-commit` | NUL-delimited staged paths on stdin | Block marker/secret, check file type, transform staged text |
| `pre-merge-commit` | Same staged-path input as `pre-commit` | Reuse pre-commit checks and transformations |
| `prepare-commit-msg` | Message file and message source in `argv[2]` | Prefix, editable template, branch/ticket prefix |
| `commit-msg` | Final message file in `argv[1]` | Prefix, append, transform message text |
| `pre-push` | Remote name/URL and ref lines on stdin | Protect branch, block deletes, validate refs |
| `pre-rebase` | Upstream and optional branch arguments | Block rebasing a protected branch |
| `post-commit` | No arguments | Log or display a commit summary |
| `post-merge` | Squash flag in `argv[1]` | Dependency or workspace-update notification |
| `post-checkout` | Previous HEAD, new HEAD, branch-checkout flag | Branch-switch or file-checkout notification |

Post-hook templates should be non-blocking and exit `0`. The profile a row implies
is not obvious from the table, so see "Pattern and profile" next.

A `pre-merge-commit` template must explain that Git leaves hook-made changes out
of an automatic merge commit. The forge can stage the fix and stop the merge so
the user can finish it with `git commit`.

## Recorded hook shapes

Dumped from a scratch repository on git 2.43.0, because several assumptions above
were wrong. Generated templates and this document follow the observations, not the
guesswork.

| Hook | What Git actually passes |
|---|---|
| `prepare-commit-msg` | `argv[1]` is the message file (`.git/COMMIT_EDITMSG`, or `.git/MERGE_MSG` for a merge). A `-m`/`-F` message appends `message`; `-c`/`-C`/`--amend` append `commit` **and the amended SHA**; `-t`/`commit.template` appends `template`; a merge appends `merge`; `merge --squash` then `git commit` appends `squash`. The plain editor case appends **nothing** - the empty buffer is the absence of a source argument, not the string `template` |
| `commit-msg` | `argv[1]` only. The file holds git's comment block whenever an editor ran, and the `>8` scissors section with `commit -v`; a `-m` message arrives without comments |
| `pre-commit` | Nothing on stdin. The NUL-delimited staged list is the forge's convention, added by the dispatcher |
| `pre-push` | `argv[1]` remote name, `argv[2]` remote URL; stdin is one line per ref: `<local ref> <local SHA> <remote ref> <remote SHA>`. A delete sends `(delete)` as the local ref with an all-zero local SHA |
| `pre-rebase` | `argv[1]` upstream; `argv[2]` the branch being rebased when one was named. `--onto A B C` passes `B` and `C` only |
| `post-merge` | `argv[1]` is `1` after a squash merge, `0` otherwise |
| `post-checkout` | `<old HEAD> <new HEAD> <flag>`; the flag is `1` for a branch switch and `0` for a file checkout |
| `post-commit` | No arguments |

Two consequences worth keeping in mind for Phase 2:

- A `prepare-commit-msg` template cannot test `argv[2] == "template"` to detect the
  empty buffer; it has to treat a missing argument as the empty editor buffer.
- Because `commit-msg` receives `MERGE_MSG` for merges, an append template signs
  merge commits too. Verified end to end: the trailer lands once, after
  `Merge branch 'topic'`, and a prefix template skips merges through its source
  guard.

## Pattern and profile

Choose the least powerful profile that can express the pattern. `SKILLS.md` §3 and
the release checklist already ask for that, and a generated unit is the forge's
best chance to set the example itself.

| Pattern family | Profile | Why |
|---|---|---|
| `transform`, message, literal replacements | `text-transform`, `mode = "map"` | `replace_map` already replaces literal strings; a unit with only `replace_map` passes `verify` and `test` today |
| `transform`, staged text, literal replacements | `text-transform` | the forge already handles staged blobs, binaries, unstaged edits, `.gitattributes` exemptions and `git commit <path>` |
| `append`, `prefix` | `exec` | no code-free operation adds text today; Option 3 would change that |
| `block-text` | `exec` | "block" needs decisions (index copy vs working copy, binary files, exemptions) |
| `block-branch`, `commit-summary`, `notify` | `exec` | git's ref lines and post-hook arguments are only readable from a script |

Consequences worth stating in the generator:

- A generated `text-transform` unit has no `entry` and no executable bit; a
  mixed-profile unit stays out of scope for the first version.
- The transform templates are the cheapest and safest of the set, so they can ship
  before the append/prefix ones.
- `--pattern transform` with regex, conditional logic or external programs keeps
  the answer "write an `exec` unit". Do not grow the settings block into a
  programming language.
- A pattern is not required to exist in both profiles. Rejecting
  `--profile text-transform --pattern append` with a readable error is the correct
  behavior, not a gap.
- **Verify while coding:** which of the remaining non-message patterns could ever
  be code-free. `text-transform` currently accepts only `pre-commit`,
  `pre-merge-commit` and `commit-msg`, so do not add rows to the table above on
  the assumption that a hook is supported.

## Core message patterns

### Prefix

Insert configured text before the existing message. The template should make the
separator explicit rather than hiding whether a blank line is inserted.

`prepare-commit-msg` is appropriate when the user should see and edit the prefix.
`commit-msg` is appropriate when the prefix must be added to the final message
after editing.

A `prepare-commit-msg` prefix has to respect the message source in `argv[2]`. The
dumped shapes (see "Recorded hook shapes") give the rule the generated template
uses:

- `message` (a `-m`/`-F` message) and `commit` (`-c`, `-C`, `--amend`) carry text,
  so a prefix is safe. The generated template lists exactly these two in `SOURCES`.
- No source argument means the empty editor buffer. It must stay empty, or the user
  can no longer abort the commit; the template therefore treats a missing argument
  as "not a source I touch".
- `template` (`-t`/`commit.template`) also arrives as an editor buffer that may be
  empty, so it is skipped for the same reason.
- `merge` and `squash` write their own messages; leave them alone.

Emptiness is decided from the message text above git's comments, so the guard holds
even when the buffer arrives pre-filled with the comment block. The conformance
runner needed a matching check: it now runs the empty-message test for
`prepare-commit-msg` too, which is what catches a unit that fills the buffer.

### Append

Insert configured text at the end of the message, normally after one blank line.
For `commit-msg`, insertion must occur before Git comments and the `commit -v`
scissors line.

Git only writes that comment block when an editor is used: a `git commit -m`
message arrives without comments, while an editor commit and `commit -v` arrive
with them. The end-of-message search therefore has to work in both shapes, and the
template tests should cover `-m`, `-F` and an editor commit (with and without
`-v`).

### Transform

Apply configured literal replacements to the existing message body while preserving
unmatched text. This is the family that does not need code at all: generate a
`text-transform` unit with `mode = "map"` and `replace_map`, which installs
without `--trust` and is already covered by `.gitattributes` exemptions and the
staged-file safety rules.

Regex, conditional logic, external programs, Unicode cluster processing and any
replacement the `map` validator rejects ("would be transformed again") remain
advanced `exec` customizations, and the generated unit should say so in a comment.

Staged-file transformation is the same story: `text-transform` on `pre-commit` or
`pre-merge-commit` already does the safe version, including unstaged-edit and
`git commit <path>` rejection. A generated `exec` adapter would only be needed for
non-literal work, and would give up safeguards that already exist.

## Additional pattern families

Hook support should also include obvious non-message patterns. Each one needs its
own options, and only the options listed are part of the first version:

| Pattern | Options | Hooks | Shipped behaviour |
|---|---|---|---|
| `block-text` | `--text MARKER` | `pre-commit`, `pre-merge-commit`, `commit-msg` | on staged hooks, reads the index copy (`git cat-file blob :path`), skips submodules, binary blobs and files over `MAX_BYTES`, and treats empty stdin as normal; on `commit-msg`, ignores comments and the scissors section so a marker in the displayed diff cannot block a commit |
| `block-branch` | `--branch NAME` (repeatable) | `pre-push`, `pre-rebase` | `pre-push` matches the remote ref, so updates and deletes are both caught and the message says which; `pre-rebase` uses `argv[2]` or the current branch. Tags and malformed lines are ignored |
| `commit-summary` | none | `post-commit` | prints `git show --oneline --shortstat`, never blocks |
| `notify` | `--message TEXT` | `post-commit`, `post-merge`, `post-checkout` | prints the message and exits `0`; `post-checkout` stays quiet for a file checkout |

These patterns should reuse the same marked-settings approach rather than
requiring users to write boilerplate.

**Verify while coding:** the exact argument and ref-line shapes above (especially
`pre-push` deletes, `post-merge` squash flag, `post-checkout` arguments) should be
confirmed by dumping them from a scratch repository before the templates are
written. Until then the table describes git's documented behavior, not the
behavior the templates were tested against.

## Generated template anatomy

Every generated entry point should identify its hook, input, safety rules, and
editable section:

```python
# Hook: commit-msg
# Input: argv[1] is the final commit-message file.
# Safety: empty messages remain empty; Git comments and scissors are preserved.
#
# ================= USER SETTINGS =================
APPEND_TEXT = """\
Crafted by Jon Allen
# Add or remove lines here.
"""

KEEP_EMPTY = True
AVOID_DUPLICATES = True
# ================= END USER SETTINGS =================
#
# Implementation follows. Edit below this line only for advanced behavior.
```

A transform template ships no code, so its settings live in the manifest instead:

```toml
[transform]
mode = "map"
replace_map = { "-" = "-" }    # literal replacements only
# Regex, conditions or external programs: write an exec unit instead.
```

A staged-file blocker template would expose its marker and explain stdin:

```python
# Hook: pre-commit
# Input: NUL-delimited staged paths on stdin.
#
# ================= USER SETTINGS =================
MARKER = "WIP"
# ================= END USER SETTINGS =================
```

### Filling `--text` safely

`--text` is pasted into generated source, so the generator must escape it rather
than interpolate it into a quoted string:

- Single-line text should be emitted via a Python literal representation (or a
  JSON-encoded string), so quotes, backslashes and control characters cannot break
  the generated file.
- A triple-quoted settings block only accepts text that cannot terminate it; if
  multiline text is supported at all, the generator writes it with explicit
  escaping and refuses the pathological cases.
- Empty `--text` is an error; a user who wants placeholders can edit the block.
- Golden tests should cover `"`, `'`, `"""`, a trailing `\`, `\n`, `\t`, non-ASCII
  and a very long value.

The exact representation is settled by writing the generator and its golden tests;
what matters here is that no template splices user text into source unescaped.

## Manifest generation

The generator should select manifest fields appropriate to the hook and pattern
instead of requiring users to reason about them independently. The rule of thumb is
the pattern and profile table above:

- `text-transform` patterns (`transform`) emit no `entry`, set `mutating = true`,
  and carry a `[transform]` block with a comment pointing at `exec` for anything
  non-literal.
- `append` and `prefix` are `exec` with `mutating = true`, because they edit the
  message file.
- `block-text`, `block-branch` are `exec` with `mutating = false`.
- `commit-summary` and `notify` are `exec`, `mutating = false`, non-blocking, and
  `continue_on_error = true` so a failing notice never skips later units. Git
  ignores a post-hook's exit status, but the dispatcher does not, and a broken
  notice should not become a broken chain.

For the append example:

```toml
schema = 1
name = "signature"
version = "0.1.0"
profile = "exec"
hooks = ["commit-msg"]
priority = 100
mutating = true
continue_on_error = false
entry = "hook.py"
```

A read-only blocker would normally use `mutating = false`. A post-hook notification
would use settings appropriate for a non-blocking post-hook. Staged-file
transformations should use the forge's mutating/restaging safeguards rather than
encouraging every generated script to implement its own index manipulation - which
is exactly what choosing `text-transform` gives for free.

Generated code should also be honest about enforcement: for an `exec` unit on
`commit-msg`, `mutating` is checked by `githook-forge test`, not by the dispatcher.
The settings comment can say so in one line, so nobody believes the flag stops a
script at run time.

## Options considered

### Option 1: One annotated all-purpose template

Generate one file containing a setting such as:

```python
PATTERN = "append"  # prefix, append, or transform
TEXT = "Crafted by Jon Allen"
```

**Benefits:** fastest prototype; no CLI changes; one file shows every pattern.

**Drawbacks:** every user receives unrelated implementation code, invalid setting
combinations are possible, the result still requires an `exec` unit and trust, and
one file cannot pick the least powerful profile per pattern.

### Option 2: Hook- and pattern-specific generated templates

Generate only the adapter and pattern selected by `--hook` and `--pattern`, with a
marked user-settings block and optional `--text`.

**Benefits:** least generated code, targeted comments, correct manifest defaults,
a scriptable CLI, and the freedom to emit a code-free `text-transform` unit
wherever the pattern allows it.

**Drawbacks:** more templates and compatibility tests to maintain.

**This is the recommended near-term approach.**

### Option 3: Declarative TOML operation pipeline

Extend `text-transform` with ordered operations:

```toml
[[transform.steps]]
op = "map"
replace_map = { "" = "" }

[[transform.steps]]
op = "append"
text = "Crafted by Jon Allen"
```

A prefix operation could use `op = "prepend"`.

**Benefits:** no Python for common cases, no executable-code trust requirement,
and explicit operation ordering.

**Drawbacks:** largest implementation effort; requires schema, validator,
dispatcher, documentation, and compatibility decisions. Full emoji-cluster
processing would still need a specialized operation or an `exec` unit.

The size of that effort is measurable today: `verify` rejects `[[transform.steps]]`
with `unknown [transform] keys: steps`, `mode` must stay within
`strip | space | map`, and `text-transform` accepts only `pre-commit`,
`pre-merge-commit` and `commit-msg` - so the schema, the validator, the accepted
hook list and the dispatcher all move together.

**This is a possible long-term direction, not a prerequisite for Option 2.**

### Option 4: Ready-made presets

Build presets on top of Option 2 or 3:

```bash
githook-forge init-unit signature --preset append-signature \
  --text "Crafted by Jon Allen"

githook-forge init-unit cleaner --preset emoji
```

**Benefits:** almost no work for supported common cases.

**Drawbacks:** potential preset sprawl and less flexibility. Presets should be
added only after the underlying hook/pattern templates are stable.

## Rules shared by all templates

- Keep empty messages empty by default so Git can still abort them, including the
  `prepare-commit-msg` `template` source where the file is the empty editor buffer.
- Protect Git comments and scissors content, and work whether or not Git wrote a
  comment block (`-m` versus an editor commit).
- Make blank-line behavior explicit and testable.
- Avoid duplicate prefix/append blocks on repeated runs.
- Define transformation order and prevent accidental repeated transformation.
- Preserve binary files and reject unsafe staged-file mutations.
- Generate non-blocking post-hook examples.
- Never overwrite existing files during initialization.
- Never splice `--text` into generated source without escaping it.
- Choose the least powerful profile that expresses the pattern, and say so in a
  comment when the user has to leave that profile for advanced behavior.
- Change nothing for callers that pass no new flags: `init-unit NAME [--ci]` keeps
  writing today's `exec` `commit-msg` unit, byte for byte, with a test that pins it.
- Comment the advanced boundary: users should know when to stop editing the
  settings block and start editing implementation code.
- Every generated combination must pass `verify` and `test` in the generator's own
  test suite before it is offered on the command line.
- Keep one source of truth: either `SKILLS.md` §5 regenerates its snippets from the
  templates, or the snippets are relabelled as advanced `exec` examples that no
  template claims to produce. The `init-unit` line in `README.md` and in
  `SKILLS.md` §1 gains the new flags at the same time.

## Implementation phases

### Phase 0: Pin what exists, then learn what Git does - done

Cheap work that must land first, because everything else is measured against it:

- A golden test that `init-unit NAME [--ci]` still writes today's unit unchanged.
- Extend the conformance empty-message check to `prepare-commit-msg`, with a note
  in the release notes: existing third-party units may start failing it. If that
  proves too disruptive, make the new check opt-in and say why.
- ~~Dump the real inputs in a scratch repository and record them here.~~ Done on
  git 2.43.0; see "Recorded hook shapes" below.

### Phase 1: Foundation and message templates - done

- Separate hook adapters, pattern renderers, and settings blocks.
- Add `--hook`, `--pattern`, the pattern/profile matrix, compatibility validation,
  and `--text` with escaping.
- Add the `transform` templates as `text-transform` units (no code, no `--trust`).
- Add `commit-msg` append and prefix templates.
- Add the `prepare-commit-msg` prefix template with the source guard.

### Phase 2: Blockers and post-hooks - done

- Add `block-text` for `pre-commit`, `pre-merge-commit` and `commit-msg`.
- Add `block-branch` for `pre-push` and `pre-rebase`.
- Add `commit-summary` and `notify` for the three post-hooks.
- Reuse the pre-commit patterns for `pre-merge-commit` with merge-specific
  comments.

### Phase 3: Composition and optional no-code operations - done for the first two

- Repeated `--hook` in the generator: done. One unit can serve both message hooks,
  both blocking inputs or both branch hooks; the generated entry dispatches on
  `GITHOOK_FORGE_HOOK`, which the dispatcher already sets.
- Stable presets: done, four of them, listed above. `emoji` is deliberately not
  one: it needs `strip_ranges`, and the `transform` pattern is literal replacement
  only.
- A declarative TOML pipeline: evaluated below, not implemented.

## Testing plan

Everything marked "done" is in `tests/test_templates.py` and runs in this
repository's suite.

- Golden-file tests for every generated hook/pattern combination. **done**
- A byte-for-byte golden test for `init-unit NAME [--ci]` with no new flags. **done**
- Manifest validation for every generated unit, including that `text-transform`
  templates carry no `entry` and no executable bit. **done**
- Invalid hook/pattern/profile combinations and helpful error messages. **done**
- `--text` escaping: `"`, `'`, `"""`, trailing `\`, `\n`, `\t`, non-ASCII, long
  values, and the empty string. **done**
- Existing-file protection and executable permissions. **done**
- Prefix/append idempotence and exact blank-line behavior. **done**
- Commit shapes: `-m`, `-F`, editor commit, editor commit with `-v`, `--amend`, and
  the `prepare-commit-msg` sources `message`, `merge` and `template`. **done**
- Empty messages, Git comments, and scissors handling, for `commit-msg` and for
  `prepare-commit-msg`. **done**
- Literal transformation ordering and unmatched-text preservation. **done**
- Staged-file binary, unstaged-edit, and partial-commit safety, plus empty stdin
  and `pre-push` delete ref lines. **done**
- Post-hook templates exit `0` with missing or unexpected arguments. **done**
- Conformance tests through the existing `githook-forge test` framework for all
  nine hook types. **done: the patterns reach all nine**
- Multi-hook units: manifest hook lists, de-duplication, one action per commit
  (no double trailer or prefix), and the runtime split between staged input and
  the message file. **done**
- Presets: each one generates a unit that passes `verify`/`test`, options can
  override the preset, and `--preset`/`--pattern` conflict. **done**

## Settled while coding

These were open questions in the first draft. The answers are what the code does.

- `--text` is emitted as a JSON-escaped double-quoted literal, which is valid Python
  and readable in the settings block. Multiline text works: `append` splits it into
  lines, `prefix` prepends it verbatim. Tests cover `"`, `'`, `"""`, a trailing
  backslash, newlines, tabs, non-ASCII and a 500-character value.
- Extending the empty-message check to `prepare-commit-msg` needed no opt-in: no
  unit in this repository regressed. Units elsewhere that fill the empty editor
  buffer will start failing `test`, which is the point; that belongs in the release
  notes.
- The generated `transform` manifest carries the `.gitattributes` exemption line
  (`#   <glob> -<name>`), because it is the one safety valve the profile has.
- Generated `exec` hooks come out at roughly 85 lines, with a docstring header of
  about eight lines plus the marked settings block. That reads well; do not add
  more commentary.
- Staged text needs no generated adapter: `--pattern transform --hook pre-commit`
  rewrites and re-stages files, refuses unstaged edits and `git commit <path>`, and
  was verified end to end.
- Append is safe on `--amend` and on merges: the existing block is searched across
  the whole message, so a second run or an amend adds nothing.
- `git rebase` that is already up to date never invokes `pre-rebase`, so a
  `block-branch` unit only proves itself when the rebase would actually move
  commits. `git rebase <other>` while on a protected branch does invoke it, and the
  message names the branch.
- `commit-msg` blockers can trust the comment/scissors rule: through a real
  `commit -v`, a marker that appears only in the displayed diff does not block.

## Still open

- The declarative pipeline, if a real need for ordered operations appears.
- Whether `test` should assert that the configured text actually appears, not just
  that the run is idempotent and leaves empty messages empty. Post-hook output is
  currently shown while `test` runs, which is useful but untidy.
- Whether `test` should also fail a unit that provably does nothing: for
  `append`/`prefix` that means "a sample message must change", and for the blockers
  it needs a `tests/fixtures/<hook>` sample containing the marker. The generation
  note covers the author; this would cover a fetched unit.
- Whether a blocker should offer "warn only" as an option, since a generated
  `block-branch` on `pre-push` is a hard refusal on day one.

## Declarative pipeline: evaluation, not implemented

Option 3 would let `text-transform` run ordered operations:

```toml
[[transform.steps]]
op = "map"
replace_map = { "WIP" = "draft" }

[[transform.steps]]
op = "append"
text = "Crafted by Jon Allen"
```

What the current code says about that shape:

- `verify` rejects it outright: `unknown [transform] keys: steps`, and `mode` must
  stay inside `strip | space | map`. So the schema, the validator and the
  documentation change together.
- `text-transform` only serves `pre-commit`, `pre-merge-commit` and `commit-msg`.
  A pipeline that can append text would first have to widen that list, and each
  step would need to know whether it is looking at a staged blob or the message
  file.
- The `map` validator's "a replacement may not be transformed again" rule becomes
  an ordering question: step 2's output is step 3's input. Today
  `Transform.apply()` loops to a fixed point, which is what makes `test`'s
  idempotence check meaningful; a pipeline runs each step once, so any step that
  cascades would fail that check until the runner learned about pipelines.
- Schema v1 has one mode per unit. Adding `steps` next to `mode` would leave two
  ways to say the same thing, so the honest version is `schema = 2` where `steps`
  replaces `mode`/`strip_ranges`/`replace_map`, with the loader lifting a v1 block
  into a single-step pipeline so existing units keep working.

Recommendation: wait. Two small units with different `priority` values already run
in a defined order, and they are easier to read, review, disable and test than one
pipeline. Build the pipeline when a real unit needs two operations that cannot be
separated, and bring the fixed-point question to that change.

## Open decisions

Product questions that the code did not have to answer:

- `commit-msg` stays the default hook for every pattern, which keeps the no-flag
  behaviour intact. Revisit only if a pattern's natural hook turns out to be a
  different one.
- `append` inserts one blank line and `prefix` inserts nothing but its own text, so
  spacing lives in `--text`. If that proves too subtle for prefix, add a separator
  setting rather than changing the default.
- One unit with several hooks is now possible; the guidance is still "one unit per
  job". Two hooks in one unit make sense when the logic is the same (a trailer, a
  marker, a protected branch). It stops making sense as soon as the hooks need
  different settings.
- If the pipeline is ever built: `schema = 2` with `steps`, not a second way to say
  `mode` inside v1.
