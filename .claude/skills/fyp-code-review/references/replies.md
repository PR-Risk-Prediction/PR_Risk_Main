# Phase 9: Reply after fixes

Read this when the author has pushed fixes for a posted review and the threads need answering. It
usually runs later, often in a different session. It publishes, so it has its own approval step.

In the commands, `<skill>` is the folder that holds this skill's SKILL.md.

## Contents

1. When to reply, and where
2. Rules
3. Outcome labels
4. Structure of a reply
5. The summary comment
6. Workflow
7. Checklist

---

## 1. When to reply, and where

| Situation | What to post |
|---|---|
| A thread's finding was fixed, fixed differently, deferred, or turned out not to hold | One reply in that thread |
| Something that belongs to no single thread: the overall outcome, severities the review lacked, fixes outside the review, what happened to numbers in the PR | One summary comment on the PR |
| A thread needs nothing said | Nothing. Do not reply only to acknowledge. |

Reply; never edit the original comment. What the review said and what turned out to be true both
belong in the history.

## 2. Rules

| # | Rule | Why |
|---|---|---|
| 1 | **Get approval of the exact final text before posting**, as for the review. | Replies go out under the person's own account too. |
| 2 | **Push the fix commit before posting**, and cite it as a bare short SHA such as 269239e, never inside backticks. | GitHub turns a SHA into a link only when the commit is on the PR, and never inside backticks. `post_replies.py` refuses if the commit is not on the PR. |
| 3 | **Say plainly where the original comment was wrong for this project**, overstated its impact, or proposed a fix that was not used. Use a **Correction to the comment above** block. | Teammates read the thread top to bottom. A silent change of course looks like the review was ignored. |
| 4 | **Keep the finding's severity.** If the reply changes it, say so and give the reason. | The colour a reader sees should be explained. |
| 5 | **Name the evidence for every claim about the fix**: a test, or what was run. | Only claim what you checked. |
| 6 | **The language rules apply.** No em-dashes or en-dashes. | The build script rejects them. |

## 3. Outcome labels

The header line of each reply ends with one of these. The build script adds it from the `status`
field.

| `status` | Label | Use when |
|---|---|---|
| `fixed` | ✅ Fixed in `<sha>` | The problem is fixed as the comment suggested. |
| `partly` | ✅ Fixed in `<sha>`, one part not followed | Fixed, but part of the suggestion was deliberately not used. The reply says which part and why. |
| `differently` | ✅ Fixed differently in `<sha>` | The problem is fixed, but not with the suggested fix. |
| `deferred` | 📌 Recorded as KNOWN_ISSUES #N | Agreed but not fixed yet. A numbered `KNOWN_ISSUES.md` entry says when it must be done. Needs `issue: N` in the header. |
| `not-fixed` | ❌ Not fixed | The finding does not hold for this project. The reply shows why. |
| `question` | ❓ Question | The author needs something clarified before deciding. |

## 4. Structure of a reply

Start from `assets/templates/reply.md`.

| Part | Required | Content |
|---|---|---|
| Header line | added by the script | Icon, "<Agent> review", "reply", the finding's severity emoji and label, the outcome label |
| Alert box | yes | The colour of the finding's severity. One bold sentence with the outcome, readable on its own. |
| **What changed** | yes, unless not fixed | The fix in plain words. Bullets if there is more than one change. |
| **Correction to the comment above** | when rule 3 applies | What the comment got wrong or overstated, with the number or the design reason. |
| **Example** | strongly recommended | A table: the input, before the fix, after the fix. |
| **How this was checked** | yes | Collapsed in `<details>`. The test names, and whether they fail on the previous code. |
| **Terms used** | when needed | As for comments. |

Replies are usually shorter than the comments they answer. The reader has just read the finding, so
the reply does not need to explain the problem again.

A reply file:

```text
comment_id: 4110424022
severity: critical
status: fixed
---
> [!CAUTION]
> **Fixed. ...**
```

A `deferred` reply also needs `issue: 29`, the `KNOWN_ISSUES.md` number.

## 5. The summary comment

One comment on the PR, posted after the replies. Start from `assets/templates/summary.md`. It
carries:

1. **A table of every thread** in severity order: number, severity, `file:line`, outcome. This is
   where a review that showed no severity gets it. Number the threads in the order they appear in the
   review and say so, since GitHub shows no numbers.
2. **Where the review was not followed as written**, one line each.
3. **Anything fixed or recorded in the same commit** that was not in the review.
4. **What the fixes mean for numbers or documents in the PR**, for example measurements that are now
   provisional.

## 6. Workflow

1. **Find the thread ids.**

   ```bash
   gh api repos/PR-Risk-Prediction/PR_Risk_Main/pulls/<N>/comments --paginate \
     --jq '.[] | select(.pull_request_review_id == <REVIEW_ID>) | "\(.id) \(.path):\(.line)"'
   ```

   If the review was posted with this skill, its id is in `temp/reviews/pr-<N>/posted_review.json`.

2. **Draft as files**: `temp/reviews/pr-<N>/replies/NN-name.md`, one per thread, and the summary in
   `temp/reviews/pr-<N>/summary.md`.

3. **Build and check.**

   ```bash
   python <skill>/scripts/build_replies.py temp/reviews/pr-<N> \
     --agent "<your own product name>" \
     --pr <N> --review-id <REVIEW_ID> --sha <short sha of the fix commit>
   ```

   It only reads from GitHub. It checks that every id belongs to the review being answered, that no
   thread gets two replies, that each body opens with the alert matching its severity, that a
   deferred reply names its issue, that the SHA is not in backticks, and that there are no dashes or
   carriage returns. It writes `replies.json` and `preview.md`.

4. **Get approval**, as for the review: the summary table, the path to `preview.md`, and the posting
   plan, meaning push first, how many replies, whether the summary is included, the reviewer name and
   the GitHub account.

5. **Push the fix, then dry-run, then post.**

   ```bash
   python <skill>/scripts/post_replies.py temp/reviews/pr-<N> --dry-run
   python <skill>/scripts/post_replies.py temp/reviews/pr-<N>
   ```

   The script refuses if the fix commit is not on the PR yet. After posting it verifies that every
   answered thread has its reply, the colour boxes rendered, and the SHA became a link.

**Posting replies is not atomic.** A review goes out in one call, but each reply is its own call and
its own notification. If one fails, the ones before it are already public. `post_replies.py` writes
every success to `posted.json` straight away and skips those ids on the next run, so a failure is
fixed and resumed, never posted twice.

## 7. Checklist

- [ ] The fix commit is pushed and is on the PR.
- [ ] One reply file per thread that needs one, with `comment_id`, `severity` and `status`.
- [ ] Every Correction block names what was wrong and gives the number or the design reason.
- [ ] Every claim about a fix names its test or what was run.
- [ ] The summary numbers the threads in review order and says so.
- [ ] `build_replies.py` prints "All checks passed."
- [ ] The person has read `preview.md` and explicitly said to post.
- [ ] After posting, the script's verification passed.
