# Phases 4 to 8: Draft, build, approve, post, verify

Read this once the findings are reproduced and you are ready to write. It covers where the drafts
live, the file format, the build checks, what to show for approval, posting, failures and
verification.

In the commands, `<skill>` is the folder that holds this skill's SKILL.md, and `<N>` is the PR number.

## Contents

1. Draft the review as files
2. Build and check
3. Get approval
4. Post
5. If posting fails
6. Verify and report

---

## 1. Draft the review as files

Drafting in files means the text the person approves is, byte for byte, the text that gets posted.

### Where

Use `temp/reviews/pr-<N>/` in the repository root. `temp/` is git-ignored; confirm it first:

```bash
git check-ignore -q temp/reviews && echo ignored
```

If it prints nothing, use your scratch folder instead. Never put review drafts in a tracked folder.

### Layout

```text
temp/reviews/
  reviewer.json             optional personal identity override, see SKILL.md
  pr-<N>/
    review.md               the review body, from assets/templates/review.md
    comments/
      01-operator-changes.md
      02-merge-commit-base.md
      ...
    payload.json            written by build_review.py
    meta.json               written by build_review.py
    preview.md              written by build_review.py
    posted_review.json      written by post_review.py after a successful post
```

Number the comment files in severity order, most severe first. The number becomes the finding number
in the summary table.

### A comment file

A few header lines, a line with three dashes, then the body, starting from
`assets/templates/comment.md`:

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

| Field | Required | Values |
|---|---|---|
| `path` | yes | Repository-relative path exactly as in the diff |
| `line` | yes | Line number in the PR head version of the file. Must be an added line. |
| `start_line` | no | First line of a range. Every line from `start_line` to `line` must be added. |
| `severity` | yes | `critical`, `high`, `medium`, `low`, `suggestion` |
| `evidence` | yes | `reproduced`, `read`, `question` |
| `category` | yes | A short word: `Correctness`, `Resource leak`, `Failure handling`, `Data`, `Tests`, `Docs vs code`, `Dependencies` |

The body must open with the alert that matches the severity.

### Choosing the anchor line

- Anchor on the line that best shows the problem: the faulty expression, the misleading docstring
  line, or the function signature.
- If the problem is that something is **missing**, anchor on the nearest added line where the fix
  would go, and say "near line X" in the text.
- For a range, prefer 2 to 10 lines. Wider ranges are hard to read in the thread.
- Comments on deleted lines need old line numbers on the left side. The scripts do not support them;
  avoid them unless the person asks.

## 2. Build and check

```bash
python <skill>/scripts/build_review.py temp/reviews/pr-<N> \
  --agent "<your own product name>" \
  --repo-path <clone with refs/prreview/pr<N>> \
  --base refs/prreview/pr<N>-base \
  --head <full 40-character head sha> \
  --pr <N>
```

It never posts. It:

1. Works out the reviewer identity and says where the icon came from.
2. Adds the header line to every comment and the review body, plus the disclaimer and a hidden marker.
3. Checks every severity and evidence value, that each body opens with the matching alert, and that
   High and Critical findings are reproduced.
4. Checks every anchor is an added line in `git diff -U0 base...head`. This prevents the 422 error.
5. Rejects em-dashes, en-dashes, carriage returns and bodies over 60,000 characters.
6. Writes `payload.json` (what will be posted), `meta.json` and `preview.md` (the same text, for
   reading).
7. Prints the reviewer, the posting target, a summary table, then "All checks passed." or a list of
   problems.

Fix every problem and rebuild until it passes. Never hand-edit `payload.json`. Edit the drafts and
rebuild.

## 3. Get approval

Show the person, in this order:

1. One line naming the audience, for example "Written for: the PR author and team members reading the
   review on GitHub."
2. The summary table the script printed.
3. The path to `preview.md`. Mention that alerts and mermaid may not render in an editor's preview,
   but will on GitHub.
4. Anything you deliberately left out, as a short list, so they can ask for it.
5. The exact posting plan: repository, PR number, head SHA, event `COMMENT`, number of comments, the
   reviewer name and icon the script chose, and the GitHub account from `gh auth status`.
6. A clear question: which comments to drop or change, and whether to post.

If they asked to see the full text in the conversation, paste each comment in full after the table.

Then **wait**. Only an explicit instruction to post is approval. "Looks good" about one comment is
not approval for the whole review. If anything changes, edit the drafts, rebuild, and show the
changed comments again.

## 4. Post

First a dry run, which runs every check and posts nothing:

```bash
python <skill>/scripts/post_review.py temp/reviews/pr-<N> --dry-run
```

Then, with approval:

```bash
python <skill>/scripts/post_review.py temp/reviews/pr-<N>
```

The script:

- refuses if `posted_review.json` exists, so a review is never posted twice,
- refuses if the PR head moved since the build, because the lines may have changed (re-fetch,
  rebuild, and get approval again),
- posts `payload.json` as one review with event `COMMENT`. Without an event GitHub would create a
  pending review that only the poster can see, which looks like a silent failure,
- writes `posted_review.json` with the review id and link,
- verifies the result (section 6).

## 5. If posting fails

| Error | Likely cause | What to do |
|---|---|---|
| 422 "Line could not be resolved" or "pull_request_review_thread.line" | An anchor is not in the diff, or the head moved | Re-fetch, rebuild against the current head. Nothing was posted. |
| 422 "commit_id is not part of the pull request" | Wrong or stale head SHA | Re-fetch the PR facts. |
| 404 | Wrong repository name, or `gh` cannot see the private repository | Check `gh auth status` for `repo` scope. |
| 401 or 403 | Not logged in, or the token lacks scope | Ask the person to run `gh auth login`. |

A failed review POST publishes nothing, so it is safe to fix and retry. Tell the person what failed
before retrying.

## 6. Verify and report

`post_review.py` verifies straight after posting:

- the number of inline comments matches what was built,
- every comment is on its intended line,
- none is outdated,
- every colour box rendered.

To re-run the check later, or on another review:

```bash
python <skill>/scripts/post_review.py temp/reviews/pr-<N> --verify-only <review id>
```

To check by hand:

```bash
gh api repos/PR-Risk-Prediction/PR_Risk_Main/pulls/<N>/comments --paginate \
  --jq '.[] | select(.pull_request_review_id == <REVIEW_ID>) | "\(.path):\(.line) side=\(.side)"'
```

`GET .../reviews/<id>/comments` shows `line: null` because that endpoint is older; use the one above.

Then tell the person:

- the review link,
- how many comments, and their severities,
- anything that did not go as planned.

Do not edit or delete posted comments unless the person asks. If they do, show the new text first,
then edit with `gh api --method PATCH repos/PR-Risk-Prediction/PR_Risk_Main/pulls/comments/<comment_id> -F body=@<file>`
(capital `-F`, which reads the value from the file).
A submitted review cannot be deleted, only edited comment by comment, which is why approval comes
first.

When the author has fixed the findings, answer each thread with a reply rather than editing the
review. See [replies.md](replies.md).
