# Writing comments people understand

Read this before drafting any comment or review body. It covers who reads the comments, the fixed
structure of a comment, the language rules, every formatting tool that renders on GitHub, the review
body, and a worked example.

## Contents

1. Who reads the comments
2. One problem per comment
3. The fixed structure
4. Language rules
5. Length
6. Formatting toolbox
7. The review body
8. Worked example: before and after

---

## 1. Who reads the comments

The readers are **the members of the final-year project team**. They know Python and they know what
the project is for: predicting risky pull requests with a graph neural network. They have usually
**not** read the module you are commenting on, and they may not know terms like "merge base",
"anonymous token" or "LCS".

So every comment must make sense to a teammate who:

- opens it from a GitHub notification, possibly on a phone,
- reads it once, top to bottom,
- has not seen your reasoning or your test scripts.

Long comments are fine **if they are easy to read**. A long comment with clear sections, bullets and
an example beats a short paragraph full of jargon. The first test review failed exactly this way:
every comment was one dense paragraph with no line breaks.

Be kind and direct. Describe the code, not the person.

| Write this | Not this |
|---|---|
| "This function returns the head itself when..." | "You forgot to handle..." |
| "The docstring says X, but the code does Y." | "This is wrong." |
| "I ran it on this input and got this output." | "This will probably break." |

## 2. One problem per comment

Each inline comment covers **one** problem. If you find a second, related problem on a nearby line,
give it its own comment, or mention it as a single "Related:" line at the end. The first test review
packed two unrelated issues into one comment, and the second one got lost.

## 3. The fixed structure

Every inline comment follows this structure. The build script adds the header line for you. Start
from `assets/templates/comment.md`.

| Part | Required | Content |
|---|---|---|
| Header line | added by the script | Icon, "<Agent> review", severity emoji and label, category, evidence |
| Alert box with summary | yes | One or two bold sentences that make sense on their own. Someone who reads only this should know what is wrong. |
| **What happens** | yes | Plain explanation of the mechanism. Bullets if there is more than one step. |
| **Why it matters** | yes | The effect on the project: which data, how often, what the model or report gets wrong. Numbers when you have them. |
| **Example** | strongly recommended | The smallest input that shows it, with expected and actual output. A table works well. |
| **Suggested fix** | yes | Concrete steps, or a `suggestion` block for a small exact fix. |
| **How this was checked** | yes for Reproduced | Collapsed `<details>` block with the script or commands and the key output. |
| **Terms used** | when needed | Short definitions of any term a teammate might not know. [glossary.md](glossary.md) has ready-made ones. |

Put a **blank line between every block.** Draft in files, so real line breaks survive. Never build a
body as one long string.

## 4. Language rules

- Write for a teammate who knows Python and the project, but has not read this module.
- One idea per sentence. Keep most sentences under 25 words.
- **No em-dashes or en-dashes.** Use a full stop, a comma or a colon. The build scripts reject them.
- Explain any term that is not everyday Python the first time you use it, or put it under
  **Terms used**.
- No unexplained abbreviations (for example LCS, B019, SZZ, NLOC).
- Avoid vague words: "robustness", "canonical", "invariant", "non-trivial", "leverage".
- Prefer numbers and concrete inputs to adjectives. "Returned 0 changed nodes" beats "fails to detect
  changes".
- Put function, file, variable and command names in backticks. The one exception is a commit SHA you
  want GitHub to link: write it bare.
- Say what you ran. Never imply you tested something you only read.
- Quote the docstring you are contradicting, in quotation marks, so the reader sees the gap.

## 5. Length

Long is fine if it is easy to read. Aim for a comment a teammate can read in about a minute. If it
needs more, move detail into the `<details>` block, not into longer paragraphs.

## 6. Formatting toolbox

All of these were checked against GitHub's renderer for this repository.

### Alert boxes (the colour)

```markdown
> [!CAUTION]
> **Summary sentence.**
```

The five types are `CAUTION` (red), `WARNING` (amber), `IMPORTANT` (purple), `NOTE` (blue) and `TIP`
(green). Each severity has one, listed in SKILL.md. Use exactly one alert per comment, as the opening
block. Do not put code blocks, tables or suggestions inside it.

### Suggestion blocks (one-click fixes)

In an inline comment, a fenced block with the language `suggestion` shows a "Commit suggestion"
button to the author:

````markdown
```suggestion
            overlap = min(end, span.end_line) - max(start, span.start_line) + 1
```
````

- It replaces **exactly** the anchored lines: `line`, or `start_line` to `line` for a range. Include
  every anchored line, with its original indentation.
- Use it only when you are sure the replacement is correct. At minimum it must parse; ideally you ran
  it.
- One suggestion block per comment. Never inside an alert, a quote or `<details>`.
- For a larger fix, use a normal ` ```python ` block and label it "Sketch, not tested".
- Suggestions only work in inline comments, not in the review body or replies.

### Collapsible detail

```markdown
<details>
<summary>How this was checked</summary>

(the blank line above is required, then normal markdown, code blocks included)

</details>
```

Use it for reproduction scripts, long outputs and secondary detail. Keep the main argument outside
it. A reader who never expands it must still understand the problem.

### Mermaid diagrams

GitHub renders fenced `mermaid` blocks in comments. Use one when a picture explains faster than
words: a flow across modules, the shape of a git history, a before and after tree.

- Stick to `flowchart LR` or `flowchart TD`. They are the most reliable.
- At most about 12 nodes.
- Put node labels in double quotes: `A["merge commit M"]`. Parentheses and colons outside quotes
  break the parser.
- Always explain the diagram in a sentence too. Email notifications and screen readers show the raw
  code.

### Tables

Best for input, expected and actual. Also good for listing several places with the same problem.
Keep them to three or four columns so they fit on a phone.

### Links to other code

A permalink to lines in the same repository, on a line by itself, renders as an embedded code
snippet:

```text
https://github.com/PR-Risk-Prediction/PR_Risk_Main/blob/<head-sha>/HeterogeneousGraphBuilding/ast_pipeline/prune.py#L329-L334
```

Use the **head SHA**, never a branch name, so the link does not drift. Use it when your comment
depends on code elsewhere, for example the caller that consumes a value.

### Headings

Inside inline comments and replies, use **bold labels** (`**What happens**`), not `#` headings, which
are too large in a comment thread. In the review body and the summary comment, `###` headings are
fine.

## 7. The review body

The review body is the top-level message of the review: the reader's map before the inline comments.
The build script adds the header line, the disclaimer and the hidden marker. You write the rest in
`review.md`, starting from `assets/templates/review.md`.

| Part | Written by | Content |
|---|---|---|
| Header line | script | Icon, "<Agent> review", PR number, short head SHA |
| Disclaimer | script | "The comments in this review were generated by <Agent>. I read each one before posting it." |
| What this PR does | you | Two or three plain sentences, as you understood it. If this is wrong, the author knows the comments may be off too. |
| Findings at a glance | you | Table of every inline comment in severity order: number, severity emoji and label, `file:line`, one-line summary. |
| Legend | you | `🔴 Critical · 🟠 High · 🟣 Medium · 🔵 Low · 🟢 Suggestion` |
| Fix these first | you | The two or three findings with the biggest effect, and why. |
| How this was checked | you | What you ran, on what, with which package versions. What you did not run. |
| Not reviewed | you | Files or areas you skipped, and why. |
| Files with nothing serious | you | List them. This is useful information, not filler. |
| Minor notes | you | Small items that did not earn an inline comment, as bullets with `file:line`. |
| What works well | you, optional | One to three specific, genuine points. Skip it rather than pad it. |

## 8. Worked example: before and after

### Before (what the first test review posted)

> **Claude:** When a PR landed as a true merge commit, its head is already an ancestor of the default
> branch, so this returns the head itself and before equals after for every file (reproduced on a
> throwaway repo). AST_DATA_AVAILABILITY §4.1 measures WildFly at 42% true merges, so that project
> would silently lose close to half its PRs. Also, `_detect_default_branch` returns the local branch
> name, which goes stale, where §7 specifies `origin/trunk`. Resolve against `origin/<branch>`, and
> when `merge-base --is-ancestor head <branch>` holds, take the base from the merge commit's first
> parent or raise `SourceUnavailable`.

What is wrong with it:

- One dense paragraph with no line breaks.
- Two unrelated problems in one comment: merge commits, and the stale local branch.
- "Ancestor", "true merge commit" and "first parent" are not explained.
- No example a reader can picture.
- The evidence is squeezed into a parenthesis.

### After (the same first problem, in the required format)

This is a complete comment file. The build script adds the header line with the icon, the reviewer's
name, the 🟠 **High** label, the category and ✅ Reproduced.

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
