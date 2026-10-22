# Phase 1: Set up and fetch the PR

Read this at the start of every review. It gets you the exact code GitHub shows, without touching the
person's working tree.

## Contents

1. Check `gh`
2. Get the PR facts
3. Fetch the code without touching the working tree
4. Confirm your diff matches GitHub
5. Read files at the PR head
6. A separate environment for running code

---

## 1. Check `gh`

The GitHub CLI does all the talking to GitHub. On Windows it is often installed but not on PATH.

```bash
gh --version || "/c/Program Files/GitHub CLI/gh.exe" --version
```

- Neither works: tell the person `gh` is not installed (https://cli.github.com) and stop.
- It works: check the login.

```bash
gh auth status
```

You need `Logged in` and `repo` among the token scopes, because the repository is private. If either
is missing, ask the person to run `gh auth login` themselves. Do not look for tokens in files,
environment variables or the keyring, and do not enter credentials yourself.

In every command in this skill, `gh` means whichever path worked. The bundled scripts find `gh` on
their own; if they cannot, set the environment variable `GH_PATH` to the full path of the executable.

Note the account `gh auth status` shows. Everything this skill posts goes out under that account.

## 2. Get the PR facts

```bash
gh pr view <N> --repo PR-Risk-Prediction/PR_Risk_Main \
  --json number,title,author,state,baseRefName,baseRefOid,headRefOid,additions,deletions,changedFiles,commits,body
```

Write down:

- **head SHA** (`headRefOid`), all 40 characters. It becomes `commit_id` when posting.
- **base branch** and its SHA.
- **additions, deletions, changedFiles**. You will use these to confirm your local diff is the diff
  GitHub shows.

## 3. Fetch the code without touching the working tree

Local branches can be stale. In the first test review, the local branch had the same name as the PR
branch but was identical to `main`. **The pull ref is the only reliable source.**

Find a clone of the repository and see where its remotes point:

```bash
git -C <clone> remote -v
```

If a remote points at `PR-Risk-Prediction/PR_Risk_Main` (often `origin`):

```bash
git -C <clone> fetch origin refs/pull/<N>/head:refs/prreview/pr<N>
git -C <clone> fetch origin <baseRefName>:refs/prreview/pr<N>-base
```

If the clone's remotes point at a fork, fetch from the organisation's URL instead:

```bash
git -C <clone> fetch https://github.com/PR-Risk-Prediction/PR_Risk_Main.git \
  refs/pull/<N>/head:refs/prreview/pr<N> \
  <baseRefName>:refs/prreview/pr<N>-base
```

If git asks for credentials, ask the person to run `gh auth setup-git`.

The `refs/prreview/` names keep these out of the way of normal branches. They change nothing in the
working tree.

## 4. Confirm your diff matches GitHub

```bash
git -C <clone> diff --shortstat refs/prreview/pr<N>-base...refs/prreview/pr<N>
git -C <clone> log --oneline refs/prreview/pr<N>-base..refs/prreview/pr<N>
```

The three dots matter: `A...B` diffs from the merge base of A and B, which is what GitHub shows. The
file count and line counts must match `changedFiles`, `additions` and `deletions`. If they do not,
stop and find out why before reviewing anything.

If the person's brief gives a base SHA and head SHA, use those, and still run this check.

## 5. Read files at the PR head

Extract files rather than checking out:

```bash
git -C <clone> show refs/prreview/pr<N>:path/to/file.py > <scratch>/pr<N>/file.py
```

Or create a temporary worktree **outside** the repository, and remove it when done:

```bash
git -C <clone> worktree add <scratch>/pr<N>-tree refs/prreview/pr<N>
# ... review ...
git -C <clone> worktree remove <scratch>/pr<N>-tree
```

`<scratch>` is a temporary folder outside the repository: your session's scratch directory if you
have one, otherwise the system temp folder.

## 6. A separate environment for running code

Reproducing bugs means running the PR's code. Make a virtual environment in your scratch folder, never
in the project's own `.venv`:

```bash
python -m venv <scratch>/venv
<scratch>/venv/Scripts/python -m pip install <only what the code under review imports>   # Windows
<scratch>/venv/bin/python -m pip install <only what the code under review imports>       # macOS, Linux
```

Install the versions pinned in `requirements.txt` or `requirements-graph.txt` where they exist (for
example `lizard==1.21.0`). Record every version you used. It goes into the review body.
