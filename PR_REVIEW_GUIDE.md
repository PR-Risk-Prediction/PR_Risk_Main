# PR Review Guide for Review Agents

This guide tells an AI review agent (Claude Code or similar) how to review a pull request on
`PR-Risk-Prediction/PR_Risk_Main` and post the review to GitHub.

Read it from start to finish before doing anything. Every rule here comes from a real review, and
most of them exist because something went wrong the first time.

> [!IMPORTANT]
> **Precedence.** Instructions the user gives for a specific review win over this guide. This guide
> wins over your own defaults. If the user's brief and this guide disagree on something that matters,
> follow the brief and mention the difference once.

---

## Contents

1. [The rules that are never broken](#1-the-rules-that-are-never-broken)
2. [Who reads the comments](#2-who-reads-the-comments)
3. [The workflow at a glance](#3-the-workflow-at-a-glance)
4. [Phase 1: Set up and fetch the PR](#4-phase-1-set-up-and-fetch-the-pr)
5. [Phase 2: Triage and plan](#5-phase-2-triage-and-plan)
6. [Phase 3: Review and reproduce](#6-phase-3-review-and-reproduce)
7. [Severity and colour coding](#7-severity-and-colour-coding)
8. [Writing a comment people understand](#8-writing-a-comment-people-understand)
9. [Formatting toolbox](#9-formatting-toolbox)
10. [The review body](#10-the-review-body)
11. [Phase 4: Draft the review as files](#11-phase-4-draft-the-review-as-files)
12. [Phase 5: Build and check the payload](#12-phase-5-build-and-check-the-payload)
13. [Phase 6: Get approval](#13-phase-6-get-approval)
14. [Phase 7: Post](#14-phase-7-post)
15. [Phase 8: Verify and report](#15-phase-8-verify-and-report)
16. [The Claude icon](#16-the-claude-icon)
17. [Project context](#17-project-context)
18. [Worked example: before and after](#18-worked-example-before-and-after)
19. [Lessons from the first test review](#19-lessons-from-the-first-test-review)
20. [Pre-post checklist](#20-pre-post-checklist)
21. [Phase 9: Reply after fixes](#21-phase-9-reply-after-fixes)
22. [Appendix A: build_review.py](#appendix-a-build_reviewpy)
23. [Appendix B: Glossary for comments](#appendix-b-glossary-for-comments)
24. [Appendix C: build_replies.py and post_replies.py](#appendix-c-build_repliespy-and-post_repliespy)

---

## 1. The rules that are never broken

| # | Rule | Why |
|---|---|---|
| 1 | **Never post anything until the user has approved the exact final text.** Show the draft, wait for a clear "yes, post", then post. | Comments go out under the user's own GitHub account. A submitted review cannot be deleted, only edited comment by comment. |
| 2 | **Always post one review with event `COMMENT`.** Never `APPROVE`, never `REQUEST_CHANGES`. | Merge decisions stay with people. Severity is shown with colour, not by blocking. |
| 3 | **All inline comments go in one `POST .../pulls/{n}/reviews` call.** Never post comments one at a time. | One notification instead of fifteen, and the review is atomic: it either all lands or none of it does. |
| 4 | **Only claim what you have checked.** Reproduce a bug before calling it one. Label anything you only read as "Read in code, not run". | The code in this project was written with heavy AI help. Its docstrings are confident and consistent, which makes them look like evidence. They are not. |
| 5 | **Use `gh` only.** If `gh` is not installed, tell the user and stop. If it is not logged in, ask the user to run `gh auth login` (the repo is private, so it needs `repo` scope). Never search the machine for tokens. | Security, and the user asked for exactly this. |
| 6 | **Anchor inline comments only on lines that the PR adds.** | GitHub rejects a comment on an untouched line with HTTP 422, and one bad anchor fails the whole review. |
| 7 | **Do not reopen settled decisions** (listed in [section 17](#17-project-context)). You may flag code that does not do what the decision says. | They were decided on measurements recorded in `docs/impl/`. |
| 8 | **Do not comment on formatting or import order.** | Noise. |
| 9 | **Plain, short sentences. No em-dashes or en-dashes anywhere.** | Team preference. The build script rejects them. |
| 10 | **Never quote secrets.** Do not open, quote or summarise `.env` files, tokens, connection strings or personal emails in a comment. | The repo holds a `.env` with real credentials. |
| 11 | **Do not change the user's working tree.** No `git checkout` of the PR branch, no `gh pr checkout`, no installing into the project `.venv`. | The user often has uncommitted work in progress. |

---

## 2. Who reads the comments

The readers are **the members of the final-year project team**. They know Python and they know what
the project is for (predicting risky pull requests with a graph neural network). They have usually
**not** read the module you are commenting on, and they may not know terms like "merge base",
"anonymous token" or "LCS".

So every comment must be understandable by a teammate who:

- opens it from a GitHub notification, possibly on a phone,
- reads it once, top to bottom,
- has not seen your reasoning or your test scripts.

Long comments are fine **if they are easy to read**. A long comment with clear sections, bullets and
an example is better than a short paragraph full of jargon. The first test review failed exactly
this way: every comment was one dense paragraph with no line breaks.

Be kind and direct. Describe the code, not the person.

| Write this | Not this |
|---|---|
| "This function returns the head itself when..." | "You forgot to handle..." |
| "The docstring says X, but the code does Y." | "This is wrong." |
| "I ran it on this input and got this output." | "This will probably break." |

---

## 3. The workflow at a glance

```mermaid
flowchart TD
    A["1. Set up and fetch the PR"] --> B["2. Triage and plan"]
    B --> C["3. Review and reproduce"]
    C --> D["4. Draft comments as files"]
    D --> E["5. Build and check payload"]
    E -->|problems| D
    E --> F["6. Show user, wait for approval"]
    F -->|changes requested| D
    F -->|explicit yes| G["7. Post one review"]
    G --> H["8. Verify and report link"]
    H -.->|"later, after the fixes"| I["9. Reply in each thread"]
```

Phases 1 to 5 are safe to run without asking. Phase 7 is the only step of the review that publishes
anything, and it only happens after phase 6 ends with an explicit approval. Phase 9 comes later,
once the author has fixed the findings. It publishes too, so it has its own approval step
([section 21](#21-phase-9-reply-after-fixes)).

---

## 4. Phase 1: Set up and fetch the PR

### 4.1 Check `gh`

On the maintainer's Windows machine `gh` is installed but **not on PATH**. Try both:

```bash
gh --version || "/c/Program Files/GitHub CLI/gh.exe" --version
```

- Neither works: tell the user `gh` is not installed and stop.
- It works: check the login.

```bash
gh auth status
```

You need `Logged in` and `repo` among the token scopes. If not, ask the user to run
`gh auth login` themselves. Do not look for tokens in files, environment variables or the keyring.

In every command below, `gh` means whichever path worked.

### 4.2 Get the PR facts

```bash
gh pr view <N> --repo PR-Risk-Prediction/PR_Risk_Main \
  --json number,title,author,state,baseRefName,baseRefOid,headRefOid,additions,deletions,changedFiles,commits,body
```

Write down:

- **head SHA** (`headRefOid`). This becomes `commit_id` when posting.
- **base branch** and its SHA.
- **additions, deletions, changedFiles**. You will use these to confirm your local diff is the same
  diff GitHub shows.

### 4.3 Fetch the code without touching the working tree

Local branches can be stale. In the first test review the local branch had the same name as the PR
branch but was identical to `main`. **The pull ref is the only reliable source.**

Local clones on the maintainer's machine:

| Path | `origin` points to | Note |
|---|---|---|
| `C:\Projects\FYP\PR_Risk_Main` | the maintainer's fork | Usually has uncommitted work. Never check out here. |
| `C:\Projects\FYP\Org\PR_Risk_Main` | `PR-Risk-Prediction/PR_Risk_Main` | Safer for fetching PR refs. |

In a clone whose `origin` is the org repo:

```bash
git fetch origin refs/pull/<N>/head:refs/prreview/pr<N>
git fetch origin <baseRefName>
```

In a clone whose `origin` is a fork, fetch from the org URL instead:

```bash
git fetch https://github.com/PR-Risk-Prediction/PR_Risk_Main.git \
  refs/pull/<N>/head:refs/prreview/pr<N> \
  <baseRefName>:refs/prreview/pr<N>-base
```

If git asks for credentials, ask the user to run `gh auth setup-git`. Do not enter credentials
yourself.

### 4.4 Confirm the diff matches GitHub

```bash
git diff --shortstat <base>...refs/prreview/pr<N>
git log --oneline <base>..refs/prreview/pr<N>
```

The three dots matter: `A...B` diffs from the merge base of A and B, which is what GitHub shows.
The file count and line counts must match `changedFiles`, `additions` and `deletions` from 4.2. If
they do not, stop and find out why before reviewing anything.

If the user's brief gives a base SHA and head SHA, use those, and still run this check.

### 4.5 Read files at the PR head

Extract files instead of checking out:

```bash
git show refs/prreview/pr<N>:path/to/file.py > <scratch>/pr<N>/file.py
```

Or create a temporary worktree **outside** the repo and remove it afterwards:

```bash
git worktree add <scratch>/pr<N>-tree refs/prreview/pr<N>
# ... review ...
git worktree remove <scratch>/pr<N>-tree
```

### 4.6 A separate environment for running code

Reproducing bugs means running the PR's code. Create a virtual environment in your scratch
directory, not in the project's `.venv`:

```bash
python -m venv <scratch>/venv
<scratch>/venv/Scripts/python -m pip install <only what the code under review imports>
```

Install the versions pinned in `requirements-graph.txt` where they exist (for example
`lizard==1.21.0`). Record every version you used; it goes into the review body.

---

## 5. Phase 2: Triage and plan

1. List the changed files with `git diff --stat`.
2. Sort them into groups and decide where effort goes:

| Group | Effort | Typical content |
|---|---|---|
| New modules | Most. Read every line at the head revision, not just the hunks. | New pipeline packages, new encoders |
| Fixes to existing files | Medium. Check the stated justification and look for callers that still assume the old behaviour. | Bug fixes referenced in `KNOWN_ISSUES.md` |
| Tools and scripts | Medium. Focus on failure handling and on what they claim to measure. | `tools/*.py` |
| Docs moves and renames | Low. Skim. Check that code still points at the new paths. | `docs/impl/**` |

3. Read the PR description, and any design doc it names under `docs/impl/`. Note every **settled
   decision** it records so you can check the code matches it.
4. Read `KNOWN_ISSUES.md`. If a finding is already recorded there, reference its number instead of
   presenting it as new.

---

## 6. Phase 3: Review and reproduce

### 6.1 Treat every docstring as a claim to test

For each docstring or comment that explains what code does or why, ask two questions:

1. **Does the code actually do this?**
2. **Does the reasoning hold on its own merits,** regardless of how confidently it is written?

Real examples from the first review, all confident and all false:

| The docstring said | What the code did |
|---|---|
| "A grammar update adds rows rather than renumbering them." | The list is sorted, so any new kind shifts every id after it. |
| "The caller emits zeroed measurements and a flag." | Nothing was zeroed and nothing checked the flag. |
| "Prefers the fetched ref, because a force-push moves the head and the ref follows." | The fetch tool skips refs that already exist, so the ref never follows. |
| "Computed here because the blob is already being fetched, so it costs nothing extra." | It fetched the blob a second time. |

### 6.2 What to hunt for

Go through this list for every file in the "new modules" and "fixes" groups.

**Correctness on realistic input**

- Write tiny fixtures that match real edits: flip an operator (`<` to `<=`, `==` to `!=`), swap two
  statements, delete a statement, rename a method, add an overload, change a type or a modifier.
- For data code, ask which version of the data you get: first commit or last commit, per-commit
  patch or whole-PR patch, current branch tip or tip at the time of the PR.

**Identity and keys**

- Are things keyed by something that is not unique? Method names without parameter types collide
  for overloads and constructors. File paths collide across renames.
- Do two loops that should agree use different matching rules (one by name, one by mapping)?

**Contracts between modules**

- A flag or field is set in one module: is it ever read downstream? (`degraded` was set and never
  read.)
- A docstring says "the caller decides": can the caller actually tell the case apart?

**Resource lifecycle**

- Subprocesses, file handles, database clients: who closes them, and what happens on the error path?
- `functools.lru_cache` on a method stores `self` in a class-level cache, so the object is never
  garbage collected and `__del__` never runs.
- When a long-lived subprocess fails, is the old process killed and waited on, or just forgotten?

**Failure behaviour.** Try each of these deliberately:

| Case | What to check |
|---|---|
| Malformed input (unparseable file, empty file) | Crash, silent garbage, or a clear flag? |
| Missing commit or object | Clean, specific exception? |
| Timeout | `subprocess.run(..., timeout=)` raises `TimeoutExpired`. Does anything catch it? |
| Partial read | Does a short read return truncated data as if it were complete? |
| One bad item in a long batch run | Does it kill a multi-hour run before the summary is written? |

**Bounds and cutoffs**

- What happens just above the cutoff? Run the same edit in a small file and in a file padded past
  the limit, and compare the output.
- Is the fallback flagged so downstream code and measurement tools can tell?
- Measure runtime before claiming a performance problem. Do not raise one you have not measured.

**Feature vectors and fixed column orders**

- Do the written keys match the declared column order exactly? Check it by running the code.
- Would a renamed key fail loudly, or silently become an all-zero column (for example via
  `.get(name, 0.0)`)?
- Is a categorical id (like `type_id`) being fed in as a continuous number?

**Dependencies**

- Every new import must be declared in `requirements.txt` or `requirements-graph.txt`, pinned where
  the output depends on the version.

**Tests**

- Are there any? Do they cover the risky paths you found? If not, say which fixtures would have
  caught the bugs.

### 6.3 Reproduce, and keep the evidence

- Put every reproduction script in your scratch directory, one per finding if practical.
- Record the exact input, the expected output and the actual output. You will paste a short version
  into the comment.
- Label each finding with how you know it:

| Evidence | Meaning | Allowed for |
|---|---|---|
| ✅ **Reproduced** | You ran code and saw the problem. | Any severity |
| 🔍 **Read in code, not run** | You traced the logic but did not execute it. | Medium and below. For High or Critical, reproduce it or downgrade. |
| ❓ **Question** | You are not sure. You are asking. | Suggestion |

### 6.4 What not to post

- Formatting, import order, naming taste.
- Anything that reopens a settled decision.
- Performance worries you have not measured.
- Speculation dressed up as a finding.
- Many small nits as separate comments. Put minor items in a "Minor notes" list in the review body.

If a file has nothing serious in it, **say so** in the review body. Do not invent something to fill
the space.

---

## 7. Severity and colour coding

Every inline comment carries one severity. The severity decides the colour of the emoji in the
header line **and** the colour of the GitHub alert box that opens the comment. The build script
enforces that the two match.

| Severity | Emoji | Alert box | Colour on GitHub | Use when | Example from PR #3 |
|---|---|---|---|---|---|
| **Critical** | 🔴 | `> [!CAUTION]` | red | Silently wrong results on common, expected input. Data loss or corruption. Secrets exposed. Breaks the pipeline for everyone. | Operator changes like `<` to `<=` produced zero changed nodes. |
| **High** | 🟠 | `> [!WARNING]` | amber | Wrong results for a meaningful subset. Contradicts a documented decision. A leak that grows with corpus size. | PRs merged with a real merge commit got an empty diff. |
| **Medium** | 🟣 | `> [!IMPORTANT]` | purple | Wrong in edge cases. A misleading docstring that will cause the next bug. Unguarded failure paths. Missing tests for risky code. | Wrong overload's complexity copied into a method node. |
| **Low** | 🔵 | `> [!NOTE]` | blue | Minor robustness, clarity or efficiency. Optional to fix. | A multi-hour run dies on one timeout without writing its summary. |
| **Suggestion** | 🟢 | `> [!TIP]` | green | An idea or a question, not a defect. | "Would a committed vocabulary file be simpler here?" |

Guidance:

- Rank by **impact on the project's results**, not by how interesting the bug is.
- If you are unsure between two levels, pick the lower one and explain the impact in the comment.
- A finding that contradicts a documented decision is at least **High**, because the decision's
  rationale no longer holds.
- The review body starts with a table of all findings in severity order, so a reader sees the red
  ones first.

---

## 8. Writing a comment people understand

### 8.1 One problem per comment

Each inline comment covers **one** problem. If you find a second, related problem on a nearby line,
give it its own comment, or mention it as a single "Related:" line at the end. The first test review
packed two unrelated issues into one comment, and the second one got lost.

### 8.2 The fixed structure

Every inline comment follows this structure. The build script adds line 1 for you.

| Part | Required | Content |
|---|---|---|
| Header line | added by script | Icon, "Claude review", severity emoji and label, category, evidence |
| Alert box with summary | yes | One or two sentences in bold that make sense on their own. Someone who reads only this should know what is wrong. |
| **What happens** | yes | Plain explanation of the mechanism. Bullets if there is more than one step. |
| **Why it matters** | yes | The effect on the project: which data, how often, what the model or report gets wrong. Use numbers when you have them. |
| **Example** | strongly recommended | The smallest input that shows it, with expected and actual output. A table works well. |
| **Suggested fix** | yes | Concrete steps, or a `suggestion` block for a small exact fix. |
| **How this was checked** | yes for Reproduced | Collapsed `<details>` block with the script or commands and the key output. |
| **Terms used** | when needed | Short definitions of any term a teammate might not know. |

Put a **blank line between every block.** Use real newline characters in the body. Never build a
body as one long string with no line breaks.

### 8.3 The template

Copy this into each comment file (see [section 11](#11-phase-4-draft-the-review-as-files)).

````markdown
> [!CAUTION]
> **One or two bold sentences: what is wrong and what it causes.**

**What happens**

Short paragraph explaining the mechanism in plain words.

- Step or case one.
- Step or case two.

**Why it matters**

- Concrete effect on the data, the graph, the model or the report.
- How often it happens, with a number if you measured one.

**Example**

| Input | Expected | Actual |
|---|---|---|
| `i < n` changed to `i <= n` | 1 updated node | 0 changed nodes |

**Suggested fix**

1. First step.
2. Second step.

<details>
<summary>How this was checked</summary>

```python
# the smallest script that shows the problem
```

Output:

```text
the key lines of output
```

</details>

**Terms used**

- *Term*: one-sentence definition.
````

### 8.4 Language rules

- Write for a teammate who knows Python and the project, but has not read this module.
- One idea per sentence. Keep most sentences under 25 words.
- No em-dashes or en-dashes. Use a full stop, a comma or a colon.
- Explain any term that is not everyday Python the first time you use it, or put it under
  **Terms used**. [Appendix B](#appendix-b-glossary-for-comments) has ready-made definitions.
- No unexplained abbreviations (for example LCS, B019, SZZ, NLOC).
- Avoid vague words: "robustness", "canonical", "invariant", "non-trivial", "leverage".
- Prefer numbers and concrete inputs to adjectives. "Returned 0 changed nodes" beats "fails to
  detect changes".
- Put function, file, variable and command names in backticks.
- Say what you ran. Never imply you tested something you only read.
- Quote the docstring you are contradicting, in quotation marks, so the reader sees the gap.

### 8.5 Length

Long is fine if it is easy to read. Aim for a comment a teammate can read in about a minute. If it
needs more than that, move detail into the `<details>` block, not into longer paragraphs.

---

## 9. Formatting toolbox

All of these were checked against GitHub's renderer for this repository. Use them.

### 9.1 Alert boxes (colour)

```markdown
> [!CAUTION]
> **Summary sentence.**
```

The five types are `CAUTION` (red), `WARNING` (amber), `IMPORTANT` (purple), `NOTE` (blue) and
`TIP` (green). Use exactly one alert per comment, as the opening block. Do not put code blocks,
tables or suggestions inside it.

### 9.2 Suggestion blocks (one-click fixes)

In an inline comment, a fenced block with the language `suggestion` shows a "Commit suggestion"
button to the author:

````markdown
```suggestion
            overlap = min(end, span.end_line) - max(start, span.start_line) + 1
```
````

Rules:

- It replaces **exactly** the anchored lines: `line`, or `start_line` to `line` for a range. Include
  every anchored line, with its original indentation.
- Only use it when you are sure the replacement is correct. At minimum it must parse; ideally you ran
  it.
- One suggestion block per comment. Never inside an alert, a quote or `<details>`.
- For a larger fix, use a normal ` ```python ` block and label it "Sketch, not tested".
- Suggestions only work in inline comments, not in the review body.

### 9.3 Collapsible detail

```markdown
<details>
<summary>How this was checked</summary>

(blank line above is required, then normal markdown, code blocks included)

</details>
```

Use it for reproduction scripts, long outputs and secondary detail. Keep the main argument outside
it; a reader who never expands it must still understand the problem.

### 9.4 Mermaid diagrams

GitHub renders fenced `mermaid` blocks in review comments. Use one when a picture explains faster
than words:

- a flow across modules or functions,
- the shape of a git history (branches, merges),
- a before and after tree structure.

Rules:

- Stick to `flowchart LR` or `flowchart TD`. They are the most reliable.
- At most about 12 nodes.
- Put node labels in double quotes: `A["merge commit M"]`. Parentheses and colons outside quotes
  break the parser.
- Always explain the diagram in a sentence as well. Email notifications and screen readers show the
  raw code.

Example:

````markdown
```mermaid
flowchart LR
    A["A: trunk when PR opened"] --> P["P: PR head"]
    A --> B["B: other work on trunk"]
    B --> M["M: merge commit"]
    P --> M
```
````

### 9.5 Tables

Best for input, expected, actual. Also good for listing several locations of the same problem.
Keep them to three or four columns so they fit on a phone.

### 9.6 Links to other code

A permalink to lines in the same repository, on a line by itself, renders as an embedded code
snippet:

```text
https://github.com/PR-Risk-Prediction/PR_Risk_Main/blob/<head-sha>/HeterogeneousGraphBuilding/ast_pipeline/prune.py#L329-L334
```

Use the **head SHA**, never a branch name, so the link does not drift. Use this when your comment
depends on code elsewhere, for example the caller that consumes a value.

### 9.7 Headings

Inside inline comments, use **bold labels** (`**What happens**`), not `#` headings; headings are too
large in a comment thread. In the review body, `###` headings are fine.

---

## 10. The review body

The review body is the top-level message of the review. It is the reader's map before the inline
comments. The build script adds the first two parts; you write the rest in `review.md`.

| Part | Written by | Content |
|---|---|---|
| Header line | script | Icon, "Claude Code review", PR number, short head SHA |
| Disclaimer | script | "The comments in this review were generated by Claude Code. I read each one before posting it." |
| What this PR does | you | Two or three sentences in plain words, as you understood it. If this is wrong, the author knows the comments may be off too. |
| Findings at a glance | you | Table of every inline comment in severity order: number, severity emoji and label, `file:line`, one-line summary. |
| Legend | you | `🔴 Critical · 🟠 High · 🟣 Medium · 🔵 Low · 🟢 Suggestion` |
| Fix these first | you | The two or three findings with the biggest effect, and why. |
| How this was checked | you | What you ran, on what, with which package versions. What you did not run. |
| Not reviewed | you | Files or areas you skipped, and why (for example "docs moves only"). |
| Files with nothing serious | you | List them. This is useful information, not filler. |
| Minor notes | you | Small items that did not earn an inline comment. Bullets with `file:line`. |
| What works well | you, optional | One to three specific, genuine points. Skip it rather than pad it. |

Template for `review.md`:

```markdown
### What this PR does

Two or three plain sentences.

### Findings at a glance

🔴 Critical · 🟠 High · 🟣 Medium · 🔵 Low · 🟢 Suggestion

| # | Severity | Where | Summary |
|---|---|---|---|
| 1 | 🔴 Critical | `diff.py:167` | Operator changes are invisible to the diff |
| 2 | 🟠 High | `source_provider.py:160` | Merge-commit PRs get an empty diff |

### Fix these first

1. **#1**, because ...
2. **#2**, because ...

### How this was checked

- Ran the new modules on small Java examples in a separate environment
  (tree-sitter 0.26.0, tree-sitter-java 0.23.5, lizard 1.21.0).
- Built a throwaway git repository to test the source provider.
- Not run: the full corpus measurement, model training.

### Not reviewed

- `docs/impl/**`: file moves only.

### Files with nothing serious

- `tools/fetch_pr_refs.py`
- `HeterogeneousGraphBuilding/dual_api_fetcher.py`

### Minor notes

- `nodes.py:499`: `rel_churn` divides AST node counts by lines, so it is not the ratio the comment
  cites.

### What works well

- One specific, genuine point.
```

---

## 11. Phase 4: Draft the review as files

Drafting in files means the text the user approves is byte for byte the text that gets posted.

### 11.1 Where

Use `temp/reviews/pr-<N>/` in the repo root. `temp/` is git-ignored; confirm it first:

```bash
git check-ignore -q temp/reviews && echo ignored
```

If it prints nothing, use your session scratch directory instead. Never create review drafts in a
tracked folder.

### 11.2 Layout

```text
temp/reviews/
  build_review.py            (copied from Appendix A)
  pr-<N>/
    review.md                the review body sections from section 10
    comments/
      01-operator-changes.md
      02-merge-commit-base.md
      ...
    payload.json             written by the script
    preview.md               written by the script
```

Number the comment files in severity order, most severe first. The number becomes the finding
number in the summary table.

### 11.3 A comment file

A small header, a line with three dashes, then the body from the template in 8.3:

```text
path: HeterogeneousGraphBuilding/ast_pipeline/source_provider.py
line: 160
severity: high
evidence: reproduced
category: Correctness
---
> [!WARNING]
> **Bold summary sentence.**

**What happens**
...
```

Header fields:

| Field | Required | Values |
|---|---|---|
| `path` | yes | Repo-relative path exactly as in the diff |
| `line` | yes | Line number in the PR head version of the file. Must be an added line. |
| `start_line` | no | First line of a range. Every line from `start_line` to `line` must be added. |
| `severity` | yes | `critical`, `high`, `medium`, `low`, `suggestion` |
| `evidence` | yes | `reproduced`, `read`, `question` |
| `category` | yes | Short word: `Correctness`, `Resource leak`, `Failure handling`, `Data`, `Tests`, `Docs vs code`, `Dependencies` |

The body **must** start with the alert matching the severity. The script checks this.

### 11.4 Choosing the anchor line

- Anchor on the line that best shows the problem: the faulty expression, the misleading docstring
  line, or the function signature.
- If the problem is that something is **missing**, anchor on the nearest added line where the fix
  would go, and say "near line X" in the text.
- For a range, prefer 2 to 10 lines. Wider ranges are hard to read in the thread.
- Comments on deleted lines need `side: LEFT` and old line numbers. The script does not support
  them; avoid them unless the user asks.

---

## 12. Phase 5: Build and check the payload

Copy [Appendix A](#appendix-a-build_reviewpy) to `temp/reviews/build_review.py` and run:

```bash
python temp/reviews/build_review.py temp/reviews/pr-<N> \
  --repo-path <clone with refs/prreview/pr<N>> \
  --base <base sha or ref> \
  --head <full head sha> \
  --pr <N>
```

It never posts. It:

1. Adds the icon header line to every comment and to the review body, plus the disclaimer.
2. Checks every severity and evidence value, and that each body opens with the matching alert.
3. Checks every anchor is an added line in `git diff -U0 base...head`. This prevents the 422.
4. Rejects em-dashes, en-dashes, carriage returns and bodies over 60,000 characters.
5. Writes `payload.json` (what will be posted) and `preview.md` (the same text, for reading).
6. Prints a summary table, then either "All checks passed." or a list of problems.

Fix every problem and re-run until it passes. Do not hand-edit `payload.json`; edit the source files
and rebuild.

---

## 13. Phase 6: Get approval

Show the user, in this order:

1. One line naming the audience, for example "Written for: the PR author and team members reading
   the review on GitHub."
2. The summary table the script printed.
3. The path to `preview.md`, and a note that alerts and mermaid may not render in VS Code's preview
   but will on GitHub.
4. Anything you deliberately left out, as a short list, so the user can ask for it.
5. The exact posting plan: repo, PR number, head SHA, event `COMMENT`, number of comments, account
   (`gh auth status` shows it).
6. A clear question: which comments to drop or change, and whether to post.

If the user asked to see full text in the chat, paste each comment in full after the table.

Then **wait**. Treat only an explicit instruction to post as approval. "Looks good" about one comment
is not approval for the whole review. If the user changes anything, edit the files, rebuild, and show
the changed comments again.

---

## 14. Phase 7: Post

### 14.1 Re-check the head just before posting

```bash
gh pr view <N> --repo PR-Risk-Prediction/PR_Risk_Main --json headRefOid --jq .headRefOid
```

If it differs from the head you reviewed, **stop** and tell the user. New commits may have moved or
changed the lines you commented on.

### 14.2 Post

```bash
gh api --method POST repos/PR-Risk-Prediction/PR_Risk_Main/pulls/<N>/reviews \
  --input temp/reviews/pr-<N>/payload.json \
  --jq '{id: .id, state: .state, user: .user.login, url: .html_url}'
```

`payload.json` always has `"event": "COMMENT"`. Without an event, GitHub creates a **pending** review
that only the user can see, which looks like a silent failure.

### 14.3 If it fails

| Error | Likely cause | What to do |
|---|---|---|
| 422 "Line could not be resolved" or "pull_request_review_thread.line" | An anchor is not in the diff, or the head moved | Re-run the build script against the current head. Nothing was posted. |
| 422 "commit_id is not part of the pull request" | Wrong or stale head SHA | Re-fetch the PR facts (4.2). |
| 404 | Wrong repo name, or `gh` lacks access to the private repo | Check `gh auth status` for `repo` scope. |
| 401 or 403 | Not logged in, or token lacks scope | Ask the user to run `gh auth login`. |

A failed review POST publishes nothing, so it is safe to fix and retry. Tell the user what failed
before retrying.

---

## 15. Phase 8: Verify and report

### 15.1 Every comment landed on the right line

```bash
gh api repos/PR-Risk-Prediction/PR_Risk_Main/pulls/<N>/comments --paginate \
  --jq '.[] | select(.pull_request_review_id == <REVIEW_ID>) | "\(.path):\(.line) side=\(.side) outdated=\(.position == null)"'
```

The count must equal the number of comments you posted, and `outdated` must be `false` for all of
them. Note that `GET .../reviews/<id>/comments` shows `line: null`; that endpoint is older, so use the
one above.

### 15.2 Formatting rendered

```bash
gh api repos/PR-Risk-Prediction/PR_Risk_Main/pulls/<N>/comments --paginate \
  -H "Accept: application/vnd.github.html+json" \
  --jq '[.[] | select(.pull_request_review_id == <REVIEW_ID>) | .body_html | test("markdown-alert")] | all'
```

This should print `true`.

### 15.3 Report

Give the user:

- the review link,
- the number of comments and their severities,
- anything that did not go as planned.

Do not edit or delete posted comments unless the user asks. If they do, edit with
`PATCH repos/.../pulls/comments/<comment_id>` and show the new text first.

When the author has fixed the findings, answer each thread with a reply rather than editing the
review. See [section 21](#21-phase-9-reply-after-fixes).

---

## 16. The Claude icon

Every review comment, review body, reply and summary comment opens with a small Claude icon, so
readers can tell at a glance that the text was machine-generated. The same icon is used for all four.

| Item | Value |
|---|---|
| File | `docs/assets/claude-icon.png` (64 by 64 PNG, shown at 16 by 16) |
| URL used in comments | `https://github.com/PR-Risk-Prediction/PR_Risk_Main/raw/f8c730d10f9da3118107fe7c4f16f046e81a6c72/docs/assets/claude-icon.png` |
| HTML | `<img src="URL" width="16" height="16" alt="Claude">` |

**Why the URL is pinned to a commit rather than `main`.** The icon was added in `f8c730d`, on the
branch of PR #3. Until that PR merges, the file does not exist on `main`, so a URL pointing at `main`
shows a broken image. A URL pinned to the commit that added the file works now and keeps working
after the merge, because GitHub keeps every pull request's commits reachable, even after a squash
merge. It also cannot change if the file on `main` is later edited or moved.

**Why it shows in a private repository.** GitHub does not send `github.com` image URLs in comments
through its image proxy. Each reader's browser fetches the icon with their own sign-in, so members of
the organisation see it and nobody else does. Checked on 2026-09-26 with GitHub's markdown rendering
API, which returns this `src` unchanged.

It is a PNG rather than an SVG because GitHub serves raw SVG files from repositories as plain text,
which browsers will not display as an image.

**Before the first post of a session**, confirm the file is still there at the pinned commit:

```bash
gh api "repos/PR-Risk-Prediction/PR_Risk_Main/contents/docs/assets/claude-icon.png?ref=f8c730d10f9da3118107fe7c4f16f046e81a6c72" --jq .size
```

- A number: fine.
- 404: tell the user, and use the fallback `🤖` in both scripts until it is resolved.

After the first post with the icon, ask the user to confirm it shows. If members see a broken image
even so, there is a second GitHub-hosted option: drag the PNG into any GitHub comment box (without
submitting), copy the `https://github.com/user-attachments/assets/...` link GitHub generates, and put
that URL into `ICON_URL` in the scripts and in this table.

---

## 17. Project context

### 17.1 What the project is

A final-year project that extends a previous team's pull request defect-prediction system. For each
pull request it builds a **heterogeneous graph** (a graph with several node types) and trains a
graph neural network on it to predict risk.

| Node type | Represents |
|---|---|
| `pr` | The pull request |
| `author` | The person who opened it |
| `commit` | Each commit in the PR |
| `file` | Each changed file |
| `method` | Each changed method (added by the AST extension) |
| `ast` | Syntax tree nodes in the changed region (added by the AST extension) |

Main folders: `DataCollection/`, `SZZAnalysis/`, `Mapping/`, `FeatureExtraction/`,
`HeterogeneousGraphBuilding/` (graph building, training and `ast_pipeline/`),
`Multi-Label-pipeline/`, `tools/`, `docs/`. See `README.md` and `docs/inherited/PIPELINE.md` for stage order.

### 17.2 Where decisions and known problems live

| Source | Use it for |
|---|---|
| `docs/impl/AST/` | Parser choice, data availability, corpus measurements |
| `docs/impl/Graph/` | Node feature design |
| `docs/impl/Feature/` | Feature inventory and expansion plan |
| `KNOWN_ISSUES.md` | Numbered list of inherited and found bugs. Fixed entries are struck through, never deleted. Reference issue numbers in comments. |
| `ATTRIBUTION.md` | What came from the previous team |

### 17.3 Settled decisions (do not reopen)

As of 2026-09-26. Check `docs/impl/` at review time for newer ones.

| Decision | Recorded in |
|---|---|
| Java is parsed with tree-sitter, not javalang | `docs/impl/AST/AST_DATA_AVAILABILITY.md` section 8 |
| "Before" is `merge-base(default branch, PR head)` and "after" is the PR head, not the merge commit | same file, section 2.3 |
| The AST extension covers Java only | `docs/impl/AST/` |
| Wholly added files emit `method` nodes but no `ast` nodes | `AST_NODES_FOR_ADDED_FILES` in `ast_pipeline/prune.py`, `docs/impl/AST/AST_CORPUS_MEASUREMENT.md` |

You **may** flag code that does not implement a decision correctly. For example, the merge-base
decision is settled, but code that computes the merge base against today's branch tip, and so gets
the wrong answer for merge-commit PRs, is a valid finding.

### 17.4 Project facts worth knowing

- GitHub reports removed files with status `removed`, never `deleted`.
- Most projects in the corpus squash or rebase merge. WildFly lands about 42 percent of PRs as true
  merge commits (`AST_DATA_AVAILABILITY.md` section 4.1).
- PR head commits are fetched into `refs/prrisk/pr/<N>` by `tools/fetch_pr_refs.py`.
- File nodes embed the PR-level `patch` text with CodeBERT, so anything that changes which `patch`
  ends up in `PRs_With_Files` changes the file embeddings.

---

## 18. Worked example: before and after

### 18.1 Before (what the first test review posted)

> **Claude:** When a PR landed as a true merge commit, its head is already an ancestor of the default
> branch, so this returns the head itself and before equals after for every file (reproduced on a
> throwaway repo). AST_DATA_AVAILABILITY §4.1 measures WildFly at 42% true merges, so that project
> would silently lose close to half its PRs. Also, `_detect_default_branch` returns the local branch
> name, which goes stale, where §7 specifies `origin/trunk`. Resolve against `origin/<branch>`, and
> when `merge-base --is-ancestor head <branch>` holds, take the base from the merge commit's first
> parent or raise `SourceUnavailable`.

What is wrong with it:

- One dense paragraph with no line breaks.
- Two unrelated problems in one comment (merge commits, and the stale local branch).
- Terms like "ancestor", "true merge commit" and "first parent" are not explained.
- No example a reader can picture.
- The evidence is squeezed into a parenthesis.

### 18.2 After (the same first problem, in the required format)

This is the content of `comments/02-merge-commit-base.md`. The build script adds the header line
with the icon, the 🟠 **High** label, the category and ✅ Reproduced.

`````markdown
path: HeterogeneousGraphBuilding/ast_pipeline/source_provider.py
line: 160
severity: high
evidence: reproduced
category: Correctness
---
> [!WARNING]
> **For a PR merged with a real merge commit, the "before" and "after" versions come out identical, so the PR gets no method or ast nodes at all.**

**What happens**

`merge_base()` asks git for the newest commit shared by the default branch *as it is today* and the PR head.

- **Squash or rebase merge:** the PR head never lands on the default branch, so git returns the commit the PR started from. This is correct.
- **Real merge commit:** the PR head *does* land on the default branch, as the merge's second parent. So the newest shared commit is the PR head itself. Before and after are the same commit.

```mermaid
flowchart LR
    A["A: trunk when the PR opened"] --> P["P: PR head"]
    A --> B["B: other work on trunk"]
    B --> M["M: merge commit"]
    P --> M
    M --> T["trunk today"]
```

`git merge-base <trunk today> P` returns **P**, because P can be reached from today's trunk through M. The answer the design needs is **A**.

**Why it matters**

- Every file in such a PR diffs as unchanged, so the pipeline emits nothing for it and raises no error.
- `docs/impl/AST/AST_DATA_AVAILABILITY.md` section 4.1 measures WildFly at 42 percent real merge commits. Close to half of that project's PRs would silently lose their code-structure signal.
- The design doc's decision (section 2.3) is "before is where the PR branched off". This code does not produce that for these PRs.

**Example**

| Setup (throwaway repository) | Expected base | Actual base |
|---|---|---|
| One-commit PR branch, merged with `git merge --no-ff` | A, where the branch started | P, the PR head itself |

**Suggested fix**

1. Detect the case with `git merge-base --is-ancestor <head> <default branch>`. It exits with 0 when the head is already on the branch.
2. When it is, compute the base against the branch as it was just before the merge: `git merge-base M^1 <head>`, where `M^1` is the merge commit's first parent.
3. If the merge commit is not known, raise `SourceUnavailable` instead of returning an empty diff, so the PR is counted as a failure rather than as "no changes".

<details>
<summary>How this was checked</summary>

```bash
git init -b main demo && cd demo
printf 'class A { int f(){ return 1; } }\n' > A.java && git add . && git commit -m base
git checkout -b feature && printf 'class A { int f(){ return 2; } }\n' > A.java && git commit -am pr
git checkout main && printf 'class B {}\n' > B.java && git add . && git commit -m other
git merge --no-ff feature -m "Merge PR"
git update-ref refs/prrisk/pr/7 feature
```

Then, with `GitSourceProvider` on this repository:

```text
merge_base(resolve_pr_head(7)) == resolve_pr_head(7)   -> True
versions_for_pr(...)["A.java"].before == .after         -> True
```

</details>

**Terms used**

- *Merge base*: the newest commit that two branches have in common.
- *Real merge commit*: a commit with two parents, made by GitHub's "Create a merge commit" button. "Squash and merge" and "Rebase and merge" do not make one.
- *First parent* (`M^1`): for a merge commit, the branch that was merged *into*, here trunk just before the merge.
`````

The stale local branch problem from the original comment becomes its own comment, with its own
severity and example.

---

## 19. Lessons from the first test review

The first review (PR #3, 2026-09-26) was a test on the maintainer's own PR. The findings were sound,
but the presentation was not good enough for teammates. These rules came out of it.

| What happened | Rule now |
|---|---|
| Every comment body was one long line, so GitHub showed a wall of text. | Bodies are built from files with real newlines, and a fixed structure with blank lines between blocks (section 8). |
| Comments were limited to two or three sentences, which forced jargon and compression. | Length is fine if it is readable. Use sections, bullets, tables and examples. |
| Terms like "anonymous token", "LCS" and "digest" were used without explanation. | Explain terms or use **Terms used** (section 8.4, Appendix B). |
| Severity appeared only in the chat table, not on GitHub. | Colour-coded severity on every comment: emoji plus a matching alert box (section 7). |
| Two unrelated problems shared one comment. | One problem per comment (section 8.1). |
| The icon was hotlinked from Wikimedia. | Icon hosted in the org repo (section 16). |
| The review body was only a disclaimer. | The review body is a summary with a findings table (section 10). |
| The approval table in the chat held the full comment text, which will not scale to long comments. | Approval uses the script's summary table plus `preview.md` (section 13). |

What worked and must be kept:

- Reproducing every finding before posting. All 15 findings were confirmed by running code.
- Checking docstring claims against behaviour.
- Anchoring only on added lines, and posting everything as one review.
- Verifying after posting that every comment landed on the right line.

---

## 20. Pre-post checklist

Tick every item before asking for approval, and again before posting.

- [ ] `gh` found and logged in with `repo` scope.
- [ ] Local diff stats match `gh pr view` (files, additions, deletions).
- [ ] Every changed code file was read at the head revision.
- [ ] Every Critical and High finding is ✅ Reproduced.
- [ ] No finding reopens a settled decision.
- [ ] No formatting or import-order comments.
- [ ] One problem per comment.
- [ ] Every comment follows the structure in 8.2 and opens with the matching alert.
- [ ] Every term a teammate might not know is explained.
- [ ] Suggestion blocks replace exactly the anchored lines and are correct.
- [ ] Mermaid diagrams use quoted labels and are also explained in text.
- [ ] No secrets, `.env` content, tokens or personal emails anywhere.
- [ ] `review.md` has every section from section 10, including files with nothing serious.
- [ ] Icon found at its pinned commit (section 16), or the script uses the 🤖 fallback.
- [ ] `build_review.py` prints "All checks passed."
- [ ] User has read `preview.md` and explicitly said to post.
- [ ] Head SHA re-checked just before posting.
- [ ] After posting: comment count, lines, `outdated=false` and alert rendering verified.

---

## 21. Phase 9: Reply after fixes

After a review is posted, the author fixes what holds up and pushes the fixes. This phase answers
each review thread with what happened to it. It usually runs later, often in a different session, and
it publishes, so it has its own approval step.

### 21.1 When to reply, and where

| Situation | What to post |
|---|---|
| A thread's finding was fixed, fixed differently, deferred, or turned out not to hold | One reply in that thread |
| Something that belongs to no single thread: the overall outcome, severities the review lacked, fixes outside the review, what happened to numbers in the PR | One summary comment on the PR |
| A thread needs nothing said | Nothing. Do not reply only to acknowledge |

Reply; never edit the original comment. What the review said and what turned out to be true both
belong in the history.

### 21.2 Rules

| # | Rule | Why |
|---|---|---|
| 1 | **Get approval of the exact final text before posting**, as in section 13. | Replies go out under the user's own account too. |
| 2 | **Push the fix commit before posting**, and cite it as a bare short SHA such as `269239e` written without backticks in the reply. | GitHub turns a SHA into a link only when the commit is on the PR, and never inside backticks. |
| 3 | **Say plainly where the original comment was wrong for this project**, overstated its impact, or proposed a fix that was not used. Use a **Correction to the comment above** block. | Teammates read the thread top to bottom. A silent change of course looks like the review was ignored. |
| 4 | **Keep the finding's severity.** If the reply changes it, say so and give the reason. | The colour a reader sees should be explained. |
| 5 | **Name the evidence for every claim about the fix**: a test, or what was run. | Same as rule 4 in section 1. |
| 6 | **Language rules from section 8.4 apply.** No em-dashes or en-dashes. | Team preference. The build script rejects them. |

### 21.3 Outcome labels

The header line of each reply ends with one of these. The build script adds it from the `status`
field.

| `status` | Label | Use when |
|---|---|---|
| `fixed` | ✅ Fixed in `<sha>` | The problem is fixed as the comment suggested. |
| `partly` | ✅ Fixed in `<sha>`, one part not followed | Fixed, but part of the suggestion was deliberately not used. The reply says which part and why. |
| `differently` | ✅ Fixed differently in `<sha>` | The problem is fixed, but not with the suggested fix. |
| `deferred` | 📌 Recorded as KNOWN_ISSUES #N | Agreed but not fixed yet. There is a numbered entry saying when it must be done. |
| `not-fixed` | ❌ Not fixed | The finding does not hold for this project. The reply shows why. |
| `question` | ❓ Question | The author needs something clarified before deciding. |

### 21.4 Structure of a reply

| Part | Required | Content |
|---|---|---|
| Header line | added by script | Icon, "Claude review", "reply", the finding's severity emoji and label, the outcome label |
| Alert box | yes | The colour of the finding's severity, as in section 7. One bold sentence with the outcome, readable on its own. |
| **What changed** | yes, unless not fixed | The fix in plain words. Bullets if there is more than one change. |
| **Correction to the comment above** | when rule 3 applies | What the comment got wrong or overstated, with the number or the design reason. |
| **Example** | strongly recommended | A table: the input, before the fix, after the fix. |
| **How this was checked** | yes | Collapsed in `<details>`. The test names, and whether they fail on the previous code. |
| **Terms used** | when needed | As in section 8. |

Replies are usually shorter than the comments they answer. The reader has just read the finding, so
the reply does not need to explain the problem again.

````markdown
> [!WARNING]
> **Fixed. One bold sentence saying what the outcome is.**

**What changed**

- First change.
- Second change.

**Correction to the comment above**

What the comment got wrong for this project, and why.

**Example**

| Input | Before the fix | After the fix |
|---|---|---|
| The smallest edit that shows it | What happened | What happens now |

<details>
<summary>How this was checked</summary>

Test `test_module.TestClass`. It fails on the previous code and passes now.

</details>
````

### 21.5 The summary comment

One comment on the PR, posted after the replies. It carries:

1. **A table of every thread** in severity order: number, severity, `file:line`, outcome. This is
   where a review that showed no severity gets it. Number the threads in the order they appear in
   the review and say so, since GitHub shows no numbers.
2. **Where the review was not followed as written**, one line each.
3. **Anything fixed or recorded in the same commit** that was not in the review.
4. **What the fixes mean for numbers or documents in the PR**, for example measurements that are now
   provisional.

### 21.6 Workflow

The same shape as phases 4 to 8.

1. **Find the thread ids.**

   ```bash
   gh api repos/PR-Risk-Prediction/PR_Risk_Main/pulls/<N>/comments --paginate \
     --jq '.[] | select(.pull_request_review_id == <REVIEW_ID>) | "\(.id) \(.path):\(.line)"'
   ```

2. **Draft as files** in `temp/reviews/pr-<N>/replies/NN-name.md`, one per thread, and the summary
   in `temp/reviews/pr-<N>/summary.md`. A reply file has a small header, a line with three dashes,
   then the body:

   ```text
   comment_id: 4110424022
   severity: critical
   status: fixed
   ---
   > [!CAUTION]
   > **Fixed. ...**
   ```

   A `deferred` reply also needs `issue: 29`, the KNOWN_ISSUES number.

3. **Build and check** with `build_replies.py` from Appendix C. It checks that every id belongs to
   the review being answered, that no thread gets two replies, that each body opens with the alert
   matching its severity, and that there are no dashes or carriage returns. It writes
   `replies.json` and `preview.md`.
4. **Get approval**, as in section 13: the summary table, the path to `preview.md`, and the posting
   plan, meaning push first, how many replies, and whether the summary is included.
5. **Push, then post** with `post_replies.py` from Appendix C.
6. **Verify**, as in 21.7.

**Posting replies is not atomic.** A review goes out in one call, but each reply is its own call and
its own notification. If one fails, the ones before it are already public. `post_replies.py` writes
every success to `posted.json` straight away and skips those ids on the next run, so a failure is
fixed and resumed, never posted twice.

### 21.7 Verify

```bash
gh api repos/PR-Risk-Prediction/PR_Risk_Main/pulls/<N>/comments --paginate \
  -H "Accept: application/vnd.github.html+json" \
  --jq '[.[] | select(.in_reply_to_id != null and (.body_html | test("Claude review")))]
        | {replies: length,
           threads: ([.[].in_reply_to_id] | unique | length),
           alerts: ([.[].body_html | test("markdown-alert")] | all),
           sha_linked: ([.[] | select(.body_html | test("Fixed in|Fixed differently"))
                         | .body_html | test("commit/<sha>")] | all)}'
```

`replies` and `threads` must both equal the number posted. `alerts` and `sha_linked` must be `true`.
If `sha_linked` is `false`, the commit was not pushed, or the SHA was written inside backticks.

### 21.8 Lessons from the first follow-up

The first follow-up (PR #3, 2026-09-26) answered the 15 threads of the first test review.

| What happened | Rule now |
|---|---|
| The guide had no reply format, so one was improvised. | This section. |
| Two review comments recommended a change that was wrong for this project. One called intended behaviour a bug; one missed that a flag was already a model feature. | Replies say so in a Correction block (rule 3). When reviewing, check a claim against the design documents, not only against the code's behaviour. |
| Several comments overstated their impact: a bug that could not affect the one project being trained on, and a size limit that 8 of 6,149 files reach. | Corrections carry the measured number. |
| The replies cite the fix commit, which only becomes a link once the commit is on the PR. | Push first (rule 2). |
| Replies are separate calls, not one atomic post. | `posted.json` and resume (21.6). |
| The first replies used the 🤖 fallback because the icon was not on `main`. | The icon URL is pinned to the commit that added it (section 16). |

### 21.9 Reply checklist

- [ ] The fix commit is pushed and is the PR head.
- [ ] One reply file per thread that needs one, with `comment_id`, `severity` and `status`.
- [ ] Every Correction block names what was wrong and gives the number or the design reason.
- [ ] Every claim about a fix names its test or what was run.
- [ ] The summary numbers the threads in review order and says so.
- [ ] `build_replies.py` prints "All checks passed."
- [ ] The user has read `preview.md` and explicitly said to post.
- [ ] After posting: reply and thread counts match, alerts rendered, SHA linked.

---

## Appendix A: build_review.py

Copy this file to `temp/reviews/build_review.py`. It needs only the Python standard library and
`git` on PATH.

```python
"""
Build and check a GitHub pull request review from a folder of draft files.

This script never posts anything. It writes payload.json (what gets posted) and
preview.md (the same text, for the human to read before approving).

Folder layout:
    review.md                  the review summary, without header or disclaimer
    comments/NN-name.md        one file per inline comment

Each comment file starts with a small header, then a line with three dashes,
then the markdown body:
    path: HeterogeneousGraphBuilding/ast_pipeline/diff.py
    line: 167
    start_line: 160            (optional, for a comment on a range of lines)
    severity: critical         (critical, high, medium, low, suggestion)
    evidence: reproduced       (reproduced, read, question)
    category: Correctness
    ---
    > [!CAUTION]
    > **One-sentence summary.**
    ...

Usage:
    python build_review.py <draft-folder> --repo-path <clone> --base <sha> --head <sha> --pr <number>
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

# Pinned to the commit that added the icon. See section 16 for why not main.
ICON_URL = (
    "https://github.com/PR-Risk-Prediction/PR_Risk_Main/raw/"
    "f8c730d10f9da3118107fe7c4f16f046e81a6c72/docs/assets/claude-icon.png"
)
ICON = f'<img src="{ICON_URL}" width="16" height="16" alt="Claude">'
# Fallback if the file cannot be found at that commit:
# ICON = "\U0001F916"

# severity key -> (emoji, label, GitHub alert type)
SEVERITY = {
    "critical": ("\U0001F534", "Critical", "CAUTION"),
    "high": ("\U0001F7E0", "High", "WARNING"),
    "medium": ("\U0001F7E3", "Medium", "IMPORTANT"),
    "low": ("\U0001F535", "Low", "NOTE"),
    "suggestion": ("\U0001F7E2", "Suggestion", "TIP"),
}
EVIDENCE = {
    "reproduced": "\u2705 Reproduced",
    "read": "\U0001F50D Read in code, not run",
    "question": "\u2753 Question",
}
DISCLAIMER = (
    "The comments in this review were generated by Claude Code. "
    "I read each one before posting it."
)
FORBIDDEN = {"\u2014": "em-dash", "\u2013": "en-dash", "\r": "carriage return"}
MAX_BODY = 60000


def added_lines(repo_path, base, head):
    """path -> set of line numbers added on the head side (the only safe anchors)."""
    diff = subprocess.run(
        ["git", "-C", repo_path, "diff", "-U0", "--no-color", f"{base}...{head}"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    result, path = {}, None
    for row in diff.splitlines():
        if row.startswith("+++ "):
            path = None if row.endswith("/dev/null") else row[6:]
            if path is not None:
                result.setdefault(path, set())
        elif row.startswith("@@") and path is not None:
            match = re.search(r"\+(\d+)(?:,(\d+))?", row)
            start, count = int(match.group(1)), int(match.group(2) or 1)
            result[path].update(range(start, start + count))
    return result


def parse_comment(file):
    text = file.read_text(encoding="utf-8")
    if "\n---\n" not in text:
        raise ValueError(f"{file.name}: missing the '---' line after the header")
    header, body = text.split("\n---\n", 1)
    meta = {}
    for row in header.splitlines():
        if row.strip():
            key, _, value = row.partition(":")
            meta[key.strip()] = value.strip()
    meta["body"] = body.strip("\n")
    meta["file"] = file.name
    return meta


def main():
    # Windows consoles default to cp1252, which cannot print the severity emoji.
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--repo-path", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--pr", required=True, type=int)
    args = ap.parse_args()

    folder = Path(args.folder)
    anchors = added_lines(args.repo_path, args.base, args.head)
    errors, comments, rows, preview = [], [], [], []

    for file in sorted((folder / "comments").glob("*.md")):
        try:
            c = parse_comment(file)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        where = f"{c['file']} ({c.get('path')}:{c.get('line')})"
        if c.get("severity") not in SEVERITY:
            errors.append(f"{where}: severity must be one of {sorted(SEVERITY)}")
            continue
        if c.get("evidence") not in EVIDENCE:
            errors.append(f"{where}: evidence must be one of {sorted(EVIDENCE)}")
            continue
        emoji, label, alert = SEVERITY[c["severity"]]
        first = next((r for r in c["body"].splitlines() if r.strip()), "")
        if first.strip() != f"> [!{alert}]":
            errors.append(f"{where}: body must open with '> [!{alert}]' for {label}")

        line = int(c["line"])
        start = int(c["start_line"]) if c.get("start_line") else None
        lines = range(start, line + 1) if start else [line]
        missing = [n for n in lines if n not in anchors.get(c["path"], set())]
        if c["path"] not in anchors:
            errors.append(f"{where}: file is not in the diff")
        elif missing:
            errors.append(f"{where}: lines {missing} are not added lines in the diff (GitHub returns 422)")

        header = (
            f"{ICON} **Claude review** \u00b7 {emoji} **{label}** \u00b7 "
            f"{c.get('category', 'General')} \u00b7 {EVIDENCE[c['evidence']]}"
        )
        body = f"{header}\n\n{c['body']}\n"
        entry = {"path": c["path"], "line": line, "side": "RIGHT", "body": body}
        if start:
            entry.update({"start_line": start, "start_side": "RIGHT"})
        comments.append(entry)

        summary = next(
            (r.strip("> *").strip() for r in c["body"].splitlines()[1:] if r.strip()), ""
        )
        rows.append(f"| {len(rows) + 1} | {emoji} {label} | `{c['path']}:{line}` | {summary} |")
        preview.append(f"## {len(rows)}. `{c['path']}:{line}`\n\n{body}")

    summary_md = (folder / "review.md").read_text(encoding="utf-8").strip("\n")
    review_body = (
        f"{ICON} **Claude Code review** \u00b7 PR #{args.pr} \u00b7 head `{args.head[:7]}`\n\n"
        f"> {DISCLAIMER}\n\n{summary_md}\n"
    )

    for name, text in [("review body", review_body)] + [
        (f"comment {c['path']}:{c['line']}", c["body"]) for c in comments
    ]:
        for char, label in FORBIDDEN.items():
            if char in text:
                errors.append(f"{name}: contains an {label}")
        if len(text) > MAX_BODY:
            errors.append(f"{name}: {len(text)} characters, over {MAX_BODY}")

    payload = {
        "commit_id": args.head,
        "event": "COMMENT",
        "body": review_body,
        "comments": comments,
    }
    (folder / "payload.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (folder / "preview.md").write_text(
        "# Review body\n\n" + review_body + "\n---\n\n# Inline comments\n\n"
        + "\n---\n\n".join(preview),
        encoding="utf-8",
    )

    print("| # | Severity | Anchor | Summary |\n|---|---|---|---|")
    print("\n".join(rows))
    print(f"\n{len(comments)} comments. Wrote payload.json and preview.md in {folder}")
    if errors:
        print("\nPROBLEMS (fix all before posting):")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    print("All checks passed.")


if __name__ == "__main__":
    main()
```

Notes:

- `--head` must be the **full** 40-character SHA, because it becomes `commit_id`.
- `--base` can be a SHA or a ref such as `refs/prreview/pr<N>-base`. The script uses three dots, so
  it diffs from the merge base, like GitHub.
- The anchor check is deliberately strict: it only accepts added lines. GitHub also accepts
  unchanged context lines inside a hunk, but those are easy to get wrong.

---

## Appendix B: Glossary for comments

Copy these definitions into a comment's **Terms used** section when you use the term.

| Term | Plain definition |
|---|---|
| AST (abstract syntax tree) | The tree a parser builds from source code. Each node is a piece of syntax such as a method, an `if` or an identifier. |
| Node kind | The type of an AST node, such as `if_statement` or `identifier`. |
| Named and anonymous nodes | In tree-sitter, named nodes are meaningful syntax (`identifier`, `binary_expression`). Anonymous nodes are punctuation, keywords and operators such as `<`, `==` or `public`. |
| tree-sitter | The parser library this project uses to turn Java into ASTs. |
| Edit script | The list of changes (insert, delete, update, move) that turns the old tree into the new one. |
| GumTree | A well-known algorithm for computing an edit script between two ASTs. `ast_pipeline/diff.py` follows its approach. |
| Merge base | The newest commit that two branches have in common. |
| PR head | The latest commit on the pull request's branch. |
| Real (true) merge commit | A commit with two parents, created by "Create a merge commit". Squash and rebase merges do not create one. |
| Squash merge | All PR commits combined into one new commit on the main branch. The original PR commits are not on the main branch. |
| First parent (`M^1`) | For a merge commit, the branch that was merged into. |
| Pull ref (`refs/pull/N/head`) | Where GitHub keeps each PR's head commit, even for PRs from forks. |
| Blob | Git's stored copy of one file's content at one point in history. |
| SZZ | The algorithm that finds which earlier commits introduced a bug, used here to label risky PRs. |
| Heterogeneous graph | A graph with more than one type of node and edge. |
| Feature vector | The list of numbers that describes one node to the model. Column order must never change. |
| Embedding | A learned vector for a category, looked up by an integer id. If the ids shift, every row silently means something else. |
| lizard | The tool used to measure per-method complexity. |
| Cyclomatic complexity | The number of independent paths through a method. More branches means a higher number. |
| NLOC | Lines of code in a method, not counting blank lines and comments. |
| `lru_cache` | A Python decorator that remembers function results. On a method it also remembers `self`, which keeps the object alive. |
| HTTP 422 | GitHub's "cannot process this" error. For reviews it usually means a comment points at a line not in the diff. |

---

## Appendix C: build_replies.py and post_replies.py

Copy both to `temp/reviews/`. They need only the Python standard library and `gh` (logged in, with
`repo` scope). `build_replies.py` never posts. `post_replies.py` posts only what `build_replies.py`
wrote, and only after the user has approved it.

### build_replies.py

```python
"""
Build and check replies to a posted review, from a folder of draft files.

This script never posts anything. It writes replies.json (what gets posted) and
preview.md (the same text, for the human to read before approving).

Folder layout:
    summary.md                 the summary comment, without header or disclaimer (optional)
    replies/NN-name.md         one file per thread being answered

Each reply file starts with a small header, then a line with three dashes, then
the markdown body:
    comment_id: 4110424022     the review comment being answered
    severity: critical         the finding's severity
    status: fixed              fixed, partly, differently, deferred, not-fixed, question
    issue: 29                  only with status deferred: the KNOWN_ISSUES number
    ---
    > [!CAUTION]
    > **One-sentence outcome.**
    ...

Usage:
    python build_replies.py <draft-folder> --pr <number> --review-id <id> --sha <fix commit>
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = "PR-Risk-Prediction/PR_Risk_Main"
# Pinned to the commit that added the icon. See section 16.
ICON_URL = (
    "https://github.com/PR-Risk-Prediction/PR_Risk_Main/raw/"
    "f8c730d10f9da3118107fe7c4f16f046e81a6c72/docs/assets/claude-icon.png"
)
ICON = f'<img src="{ICON_URL}" width="16" height="16" alt="Claude">'

SEVERITY = {
    "critical": ("\U0001F534", "Critical", "CAUTION"),
    "high": ("\U0001F7E0", "High", "WARNING"),
    "medium": ("\U0001F7E3", "Medium", "IMPORTANT"),
    "low": ("\U0001F535", "Low", "NOTE"),
    "suggestion": ("\U0001F7E2", "Suggestion", "TIP"),
}
STATUSES = ("fixed", "partly", "differently", "deferred", "not-fixed", "question")
DISCLAIMER = (
    "The replies in this follow-up were generated by Claude Code. "
    "I read each one before posting it."
)
FORBIDDEN = {"\u2014": "em-dash", "\u2013": "en-dash", "\r": "carriage return"}
MAX_BODY = 60000


def gh_path():
    found = shutil.which("gh")
    if found:
        return found
    fallback = Path(r"C:\Program Files\GitHub CLI\gh.exe")
    if fallback.exists():
        return str(fallback)
    sys.exit("gh not found. Install it and run `gh auth login`.")


def review_comment_ids(pr, review_id):
    out = subprocess.run(
        [gh_path(), "api", f"repos/{REPO}/pulls/{pr}/comments", "--paginate",
         "--jq", f".[] | select(.pull_request_review_id == {review_id}) | .id"],
        capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout
    return {int(x) for x in out.split()}


def outcome(status, sha, issue):
    return {
        "fixed": f"\u2705 Fixed in {sha}",
        "partly": f"\u2705 Fixed in {sha}, one part not followed",
        "differently": f"\u2705 Fixed differently in {sha}",
        "deferred": f"\U0001F4CC Recorded as KNOWN_ISSUES #{issue}",
        "not-fixed": "\u274C Not fixed",
        "question": "\u2753 Question",
    }[status]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--pr", required=True, type=int)
    ap.add_argument("--review-id", required=True, type=int)
    ap.add_argument("--sha", required=True, help="short SHA of the pushed fix commit")
    args = ap.parse_args()

    folder = Path(args.folder)
    valid_ids = review_comment_ids(args.pr, args.review_id)
    errors, replies, rows, preview, seen = [], [], [], [], set()

    for file in sorted((folder / "replies").glob("*.md")):
        text = file.read_text(encoding="utf-8")
        if "\n---\n" not in text:
            errors.append(f"{file.name}: missing the '---' line after the header")
            continue
        header, body = text.split("\n---\n", 1)
        meta = {}
        for row in header.splitlines():
            if row.strip():
                key, _, value = row.partition(":")
                meta[key.strip()] = value.strip()

        missing = [k for k in ("comment_id", "severity", "status") if not meta.get(k)]
        if missing:
            errors.append(f"{file.name}: missing {missing}")
            continue
        cid = int(meta["comment_id"])
        severity, status = meta["severity"], meta["status"]
        if cid not in valid_ids:
            errors.append(f"{file.name}: {cid} is not a comment of review {args.review_id}")
        if cid in seen:
            errors.append(f"{file.name}: a second reply to {cid}")
        seen.add(cid)
        if severity not in SEVERITY:
            errors.append(f"{file.name}: severity must be one of {sorted(SEVERITY)}")
            continue
        if status not in STATUSES:
            errors.append(f"{file.name}: status must be one of {list(STATUSES)}")
            continue
        if status == "deferred" and not meta.get("issue"):
            errors.append(f"{file.name}: a deferred reply needs 'issue: <KNOWN_ISSUES number>'")
            continue

        emoji, label, alert = SEVERITY[severity]
        first = next((r for r in body.splitlines() if r.strip()), "")
        if first.strip() != f"> [!{alert}]":
            errors.append(f"{file.name}: body must open with '> [!{alert}]' for {label}")

        label_text = outcome(status, args.sha, meta.get("issue"))
        full = (
            f"{ICON} **Claude review** \u00b7 reply \u00b7 {emoji} **{label}** \u00b7 "
            f"{label_text}\n\n{body.strip()}\n"
        )
        replies.append({"comment_id": cid, "file": file.name, "body": full})
        rows.append(f"| {len(rows) + 1} | {file.stem} | {emoji} {label} | {label_text} |")
        preview.append(f"## {file.stem}\n\n{full}")

    summary_body = None
    summary_file = folder / "summary.md"
    if summary_file.exists():
        summary_body = (
            f"{ICON} **Claude Code review** \u00b7 PR #{args.pr} \u00b7 follow-up \u00b7 "
            f"fixes in {args.sha}\n\n> {DISCLAIMER}\n\n"
            + summary_file.read_text(encoding="utf-8").strip() + "\n"
        )

    for name, text in [("summary", summary_body or "")] + [
        (r["file"], r["body"]) for r in replies
    ]:
        for char, label in FORBIDDEN.items():
            if char in text:
                errors.append(f"{name}: contains an {label}")
        if len(text) > MAX_BODY:
            errors.append(f"{name}: {len(text)} characters, over {MAX_BODY}")

    (folder / "replies.json").write_text(
        json.dumps({"pr": args.pr, "summary": summary_body, "replies": replies},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (folder / "preview.md").write_text(
        ("# Summary comment\n\n" + summary_body + "\n---\n\n" if summary_body else "")
        + "# Replies\n\n" + "\n---\n\n".join(preview),
        encoding="utf-8",
    )

    print("| # | Reply | Severity | Outcome |\n|---|---|---|---|")
    print("\n".join(rows))
    unanswered = len(valid_ids - seen)
    print(f"\n{len(replies)} replies, {unanswered} threads without one, "
          f"summary {'included' if summary_body else 'not included'}.")
    print(f"Wrote replies.json and preview.md in {folder}")
    if errors:
        print("\nPROBLEMS (fix all before posting):")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    print("All checks passed.")


if __name__ == "__main__":
    main()
```

### post_replies.py

```python
"""
Post the replies.json written by build_replies.py: one reply per thread, then
the summary comment.

Replies are separate API calls, so posting is not atomic. Every success is
written to posted.json at once, and anything already in posted.json is skipped,
so after a failure the run is fixed and started again without posting twice.

Usage:
    python post_replies.py <draft-folder> [--no-summary]
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = "PR-Risk-Prediction/PR_Risk_Main"


def gh_path():
    found = shutil.which("gh")
    if found:
        return found
    fallback = Path(r"C:\Program Files\GitHub CLI\gh.exe")
    if fallback.exists():
        return str(fallback)
    sys.exit("gh not found. Install it and run `gh auth login`.")


def post(endpoint, body):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"body": body}, f, ensure_ascii=False)
        path = f.name
    try:
        result = subprocess.run(
            [gh_path(), "api", "--method", "POST", endpoint, "--input", path,
             "--jq", "{id: .id, url: .html_url, reply_to: .in_reply_to_id}"],
            capture_output=True, text=True, encoding="utf-8",
        )
    finally:
        Path(path).unlink(missing_ok=True)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--no-summary", action="store_true")
    args = ap.parse_args()

    folder = Path(args.folder)
    payload = json.loads((folder / "replies.json").read_text(encoding="utf-8"))
    pr = payload["pr"]
    log_file = folder / "posted.json"
    posted = json.loads(log_file.read_text(encoding="utf-8")) if log_file.exists() else []
    done = {entry["answers"] for entry in posted}

    def record(answers, out):
        posted.append({"answers": answers, **out})
        log_file.write_text(json.dumps(posted, indent=2), encoding="utf-8")

    for reply in payload["replies"]:
        if reply["comment_id"] in done:
            print(f"skip {reply['file']}: already posted")
            continue
        try:
            out = post(f"repos/{REPO}/pulls/{pr}/comments/{reply['comment_id']}/replies",
                       reply["body"])
        except RuntimeError as exc:
            sys.exit(f"FAILED on {reply['file']}: {exc}\nFix it and run again; "
                     f"the {len(posted)} already posted will be skipped.")
        record(reply["comment_id"], out)
        print(f"ok   {reply['file']:32s} reply {out['id']} to {out['reply_to']}")

    if payload.get("summary") and not args.no_summary and "summary" not in done:
        try:
            out = post(f"repos/{REPO}/issues/{pr}/comments", payload["summary"])
        except RuntimeError as exc:
            sys.exit(f"FAILED on the summary: {exc}")
        record("summary", out)
        print(f"ok   summary {out['url']}")

    print(f"\n{len(posted)} comments posted in total. Log in {log_file}")


if __name__ == "__main__":
    main()
```
