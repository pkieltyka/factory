# Hide Claude Code's sandbox mount points from `git status` (#306)

Found in qa3. The issue's "Done when" list is the acceptance criteria. Scope from @operator: unit tests and the fake QA gate, no real-agent or e2e run.

Base: master `0d4eca9`. Suggested branch: `peter/306-sandbox-exclude`.

## Decision

`up` appends one marked block to the repository's shared `info/exclude`, found with `git rev-parse --git-common-dir`. Every worktree reads that file, so one write covers the main checkout and every member worktree. Nothing is committed and `.gitignore` is not touched.

- **One list.** `SANDBOX_MOUNTS` in `skill/scripts/factory.py` holds the 24 names: the issue's 16 plus the eight `.claude` entries @lead-dev-2 found (`agents`, `commands`, `launch.json`, `loop.md`, `output-styles`, `routines`, `scheduled_tasks.json`, `workflows`). I saw the same 22 untracked names in my own worktree.
- **Anchored.** Each name is written as `/name`, so it matches only at the top of a checkout. `sub/.bashrc` stays visible.
- **A real directory stays visible.** A mount point is an empty file, never a directory (`.claude/.cc-writes` is the one exception: it is a directory, so it has a single line). So each file name gets a second line, `!/name/`, which takes a directory of that name back out. Without it, `/.vscode` or `/.claude/commands` would also hide every new untracked file inside a project's own tracked `.vscode/` or `.claude/commands/`, and `git add` would refuse it. This goes beyond "anchor with a leading /": @operator, strike the second line if you don't want it, and the block is 24 lines instead of 47.
- **Append only.** Factory adds the lines that are missing and never changes or removes a byte already in the file. The first run writes the marker and all lines. A rerun finds nothing missing, opens the file read-only and writes nothing. If a later Factory version has a longer list, the new lines are appended and no second marker is written. An owner who wants one name visible adds `!/name` after the block.
- **Never stops `up`.** No Git, or a checkout that is in no repository: nothing happens and nothing is printed. A file that cannot be written (for example `.git` read-only in the operator's sandbox): one warning on stderr, and `up` carries on.
- **Two `up` runs at once** (two `hc` cores, or two checkouts of one repository): the write holds an exclusive `flock` on the exclude file and reads it again under the lock, so the second run finds the block and writes nothing.
- **Always, not only with Claude members.** The operator's own Claude Code session makes the same files, and Factory does not know the operator's harness before `up`. The block is harmless on a team with no Claude Code.

## The change

### 1. `skill/scripts/factory.py`, in the worktrees section, just above `ensure_worktree`

```python
SANDBOX_MOUNTS = (  # paths Claude Code's Linux sandbox mounts over in a working directory, creating the missing ones (#306).
    ".bash_profile", ".bashrc", ".gitconfig", ".gitmodules", ".idea", ".mcp.json", ".profile", ".ripgreprc", ".vscode",
    ".zprofile", ".zshrc", ".claude/.cc-writes/", ".claude/agents", ".claude/commands", ".claude/hooks",
    ".claude/launch.json", ".claude/loop.md", ".claude/output-styles", ".claude/routines", ".claude/scheduled_tasks.json",
    ".claude/settings.json", ".claude/settings.local.json", ".claude/skills", ".claude/workflows",
)                   # a name ending in "/" is a directory; every other one is an empty file
EXCLUDE_MARK = "# factory: Claude Code sandbox mount points"


def sandbox_exclude_lines():
    """The lines for Git's info/exclude: each name at the top of a checkout. A file's name gets a second line that
    takes a real directory of that name back out, so a project's own .vscode/ or .claude/commands/ stays visible."""
    lines = []
    for name in SANDBOX_MOUNTS:
        lines += ["/" + name] if name.endswith("/") else ["/" + name, f"!/{name}/"]
    return [line.encode() for line in lines]


def exclude_sandbox_mounts(root):
    """Append the lines that are missing to the repository's shared info/exclude, which every worktree reads, under
    one marker line. Nothing already in the file is changed or repeated. -> the file when this call wrote to it,
    None when nothing was missing or root is in no Git repository. Raises OSError when the file cannot be written."""
    try:
        found = repo_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    except FileNotFoundError:
        return None                                  # no git on PATH
    if found.returncode:
        return None                                  # not in a Git repository
    path = pathlib.Path(os.fsdecode(found.stdout.removesuffix(b"\n")), "info", "exclude")

    def missing(text):
        have = text.splitlines()
        add = [line for line in sandbox_exclude_lines() if line not in have]
        return ([] if not add or EXCLUDE_MARK.encode() in have else [EXCLUDE_MARK.encode()]) + add

    try:
        if not missing(path.read_bytes()):
            return None                              # the usual rerun: read only, so a read-only .git is fine
    except FileNotFoundError:
        path.parent.mkdir(exist_ok=True)
    with open(path, "a+b") as file:
        fcntl.flock(file, fcntl.LOCK_EX)             # two ups at once, in two hc cores, still write one block
        file.seek(0)
        old = file.read()
        add = missing(old)
        if not add:
            return None
        file.write((b"" if not old or old.endswith(b"\n") else b"\n") + b"".join(line + b"\n" for line in add))
    return path
```

`fcntl`, `os`, `pathlib` and `repo_git` are already there. `repo_git` clears inherited `GIT_*` variables.

### 2. `_up`, just before `unsaved = _settle_current_launches(cfg, state, hc, team, log)`

```python
    try:
        if excluded := exclude_sandbox_mounts(cfg.root):
            print(f"excluded Claude Code's sandbox mount points from git status in {excluded}")
    except (OSError, subprocess.SubprocessError) as error:
        print(f"warning: could not exclude Claude Code's sandbox mount points from git status ({error}); they may"
              " show as untracked files: never stage or delete them", file=sys.stderr)
```

This is after the preflight (`checked`) and after `update_team`, so a refused `up` leaves Git's files alone. It is before the `if not plans: return`, so it also runs when every member is already running.

### 3. `skill/references/leading.md` line 95

After "…do not delete one while a sandboxed command may be running." and before "While the lock exists…", add this sentence on the same line:

> `up` lists them in the repository's `.git/info/exclude`, which every worktree reads, so `git status` leaves them out and `git status --ignored` shows them.

The rest of the line stays, "never stage them, and do not delete one" included. The members' briefs ("harness sandboxes may expose unrelated placeholders") stay as they are.

### 4. `specs/projects/factory/functional_spec.md`, the `up` row (line 82)

After the sentence that ends "…and sends its brief once it is ready (§6)." add: "In a Git repository it also lists Claude Code's sandbox mount points once in the shared `info/exclude` (#306); if that fails it warns and carries on."

### 5. Tests, in `tests/test_factory.py`

All need Git: `@unittest.skipUnless(GIT, "git is not installed")`. Use `e2e.git` as `WorktreeTests` does.

In `TeamCommandTests` (it runs `up` in-process with `self.cmd(self.operator, "up", "lead-dev")`; `self.root` is not a repository until the test runs `git init` there):

- `test_up_excludes_sandbox_mount_points_once` (the QA row). `git init` in `self.root`; write `.git/info/exclude` as `b"cache.txt"` with no final newline; make an empty file for every name in `SANDBOX_MOUNTS` that does not end in `/`. Run `up lead-dev`: exit 0; stdout has "excluded Claude Code's sandbox mount points" once; the file is exactly `b"cache.txt\n"` + the marker line + `sandbox_exclude_lines()`, one per line; `git status --porcelain=v1 --untracked-files=all` names none of the mount points. Run `up lead-dev` again: exit 0, the file's bytes and `st_mtime_ns` are unchanged, and stdout does not have the line.
- `test_up_warns_when_the_exclude_cannot_be_written`. `git init`; replace `.git/info/exclude` with a directory. `up lead-dev` exits 0, starts the member, and stderr has "warning: could not exclude Claude Code's sandbox mount points". A directory is used because a `chmod` does not stop root.

In a new class `SandboxExcludeTests`, after `WorktreeTests`, calling `factory.exclude_sandbox_mounts` directly on `Env(git=True)`:

- `test_one_block_covers_a_worktree_and_keeps_real_paths`. Commit a tracked `.vscode/settings.json`. Add a linked worktree. Make the empty files in both checkouts, except `.vscode`, which is tracked there. One call on the main checkout. Then: both checkouts hide the mount points; a change to `.vscode/settings.json` shows as modified; a new `.vscode/new.json` shows as untracked; in the worktree, a real directory `.claude/commands/` with a file shows; `sub/.bashrc` shows.
- `test_missing_lines_join_the_block_and_the_rest_stays`. After a first call, rewrite the file without two of the lines and with a line of the owner's at the end. The call returns the path; the marker is there once; the owner's line and every earlier byte are kept; a second call returns `None`.
- `test_no_repository_and_no_git_do_nothing`. A plain directory returns `None` and gains no file. With `PATH` patched to an empty directory the call returns `None`.

In `SkillTextTests`:

- `test_leading_names_the_sandbox_exclude`. One line of `leading.md` holds "`.git/info/exclude`", "which every worktree reads" and "never stage them, and do not delete one".

### 6. `tests/qa.toml`, right after QA-083

```toml
[[check]]
id = "QA-084"
rule = "After up, Claude Code's sandbox mount points are listed once in the repository's shared info/exclude, git status leaves them out, and a second up changes nothing."
source = "#306"
by = "unit"
test = "TeamCommandTests.test_up_excludes_sandbox_mount_points_once"
```

QA-084 is unused: the highest ID is QA-083. It is a unit row and it gates.

## Rejected

- **Excluding all of `.claude/`.** It would hide a project's own untracked `.claude` files (@lead-dev-2, @operator).
- **Unanchored names.** They would match in every subdirectory and hide a nested project's files (@lead-dev).
- **A begin and an end marker, with the block replaced on each run.** It rewrites the owner's file, and needs a rule for a block whose end marker is gone. Appending the missing lines gives the same result with no rewrite.
- **A temp file and `os.replace`.** It replaces a symlinked exclude file with a copy, and needs to create files in `.git/info`, which a sandbox may forbid while it allows the append.
- **Writing only when the team has a Claude Code member.** The operator's session makes the files too.
- **Writing `.gitignore`.** The issue rules it out: nothing is committed.

## Steps

1. Create the branch from `0d4eca9` and cherry-pick this plan.
2. Add the tests from section 5. They fail: `factory` has no `exclude_sandbox_mounts`, and `up` writes nothing.
3. Add section 1 and section 2. The five code tests pass.
4. Make the text changes from sections 3 and 4. The `SkillTextTests` test passes.
5. Add the row from section 6.
6. Run `python3 tests/test_factory.py`, `FACTORY_TEST_HC=real python3 tests/test_factory.py` and `python3 tests/qa.py run --fake`. The fake gate passes with one more row than at the base (38 at `c215e2c`, as @reviewer reported for #295).
7. `git diff --stat 0d4eca9` names only this plan, `skill/scripts/factory.py`, `skill/references/leading.md`, `specs/projects/factory/functional_spec.md`, `tests/qa.toml` and `tests/test_factory.py`.

## What I checked

I applied sections 1 and 2 to a scratch clone at `5db8dfe` (master `0d4eca9` plus my plan commits) and ran, with Git 2.56.1:

- The full fake-`hc` unit suite: 803 tests pass, 29 skipped. No existing test needs a change, the new stdout line included.
- The two `TeamCommandTests` tests of section 5, written out as described: both pass.
- A script against real repositories: the first call writes 1 marker and 47 lines after an existing line with no final newline; a rerun leaves bytes and mtime unchanged; a linked worktree is covered by the one write; a tracked `.vscode/settings.json` shows as modified and a new file beside it as untracked; real `.idea/`, `.claude/commands/` and `.claude/skills/` directories stay visible; `sub/.bashrc` stays visible; a missing `info` directory is created; a plain directory and a `PATH` without `git` return `None`; an exclude path that is a directory raises `IsADirectoryError`; 48 calls from 12 processes at once leave one marker and no repeated line; `git submodule add` still works with `/.gitmodules` excluded.
- The block against the real mount points: with the 47 lines passed as `core.excludesFile`, `git status --porcelain --untracked-files=all` in my worktree goes from 22 untracked entries to none, and the main checkout from 12 to none. Inside the sandbox these are character devices, and they are hidden too.
- `.git/info/exclude` of the main checkout is writable from my sandboxed session (`test -w`). I did not write to it.

## Risks and open points

- **A new file with one of these names.** A project that creates its first `.mcp.json`, `.gitconfig` or `.claude/settings.json` after `up` does not see it in `git status`, and `git add` refuses it until `-f`, naming the ignore rule. Tracked files are not affected, and directories are not affected because of the second line. This comes with the issue's approach.
- **The list follows Claude Code's version.** A new mount point shows as untracked until its name is added to `SANDBOX_MOUNTS`; the next `up` then appends it.
- **A team whose `FACTORY.md` is in a subdirectory of its repository.** Shared-checkout members start there, so their mount points are in that subdirectory and the anchored lines miss them. Worktree members are covered. Not handled here; `git rev-parse --show-prefix` gives the prefix if someone needs it.
- **An operator whose sandbox makes `.git` read-only** gets the warning on each `up` until one run can write the block. Reruns after that only read.
- **Not run:** the real-`hc` unit suite, `qa.py run --fake` (my sandbox cannot write its results folder) and any real-agent run. The first two are step 6; the third is out of scope for this ticket.
