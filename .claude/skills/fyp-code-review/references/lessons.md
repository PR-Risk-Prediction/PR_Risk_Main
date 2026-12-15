# Lessons from the first review and follow-up

Read this when a rule in the skill seems odd, or when proposing a change to the skill. Every rule came
from something that went wrong, or something that worked and must be kept.

The first test review was posted on PR #3 on 2026-09-26, on the maintainer's own PR, by Claude Code.
Its 15 threads were answered with replies after the fixes landed.

## The review

| What happened | Rule now |
|---|---|
| Every comment body was one long line, so GitHub showed a wall of text. | Bodies are drafted in files with real newlines, in a fixed structure with blank lines between blocks. |
| Comments were limited to two or three sentences, which forced jargon and compression. | Length is fine if it is readable: sections, bullets, tables and examples. |
| Terms like "anonymous token", "LCS" and "digest" were used without explanation. | Explain terms, or use **Terms used** and the glossary. |
| Severity appeared only in the approval table, not on GitHub. | Colour-coded severity on every comment: an emoji plus a matching alert box. |
| Two unrelated problems shared one comment. | One problem per comment. |
| The icon was hotlinked from an outside website. | Icons live in the repository, linked with a URL pinned to the commit that added them. |
| The review body was only a disclaimer. | The review body is a summary with a findings table. |
| The approval table held the full comment text, which does not scale to long comments. | Approval uses the script's summary table plus `preview.md`. |
| Reviewer name and icon were fixed to one agent. | The agent names itself with `--agent`; icons come from a shared list. |

## The follow-up

| What happened | Rule now |
|---|---|
| There was no reply format, so one was improvised. | replies.md. |
| Two review comments recommended a change that was wrong for this project. One called intended behaviour a bug; one missed that a flag was already a model feature. | Replies say so in a Correction block. When reviewing, check claims against the design documents, not only against the code's behaviour. |
| Several comments overstated their impact: a bug that could not affect the one project being trained on, and a size limit that 8 of 6,149 files reach. | Measure impact on the data actually used, and put the number in the comment. Corrections carry the measured number. |
| The replies cite the fix commit, which only becomes a link once the commit is on the PR. | Push first. `post_replies.py` checks. |
| Replies are separate calls, not one atomic post. | `posted.json` and resume. |
| The first replies used the robot emoji because the icon was not on `main`. | Icon URLs are pinned to the commit that added the file, not to `main`. |

## What worked and must be kept

- Reproducing every finding before posting. All 15 findings were confirmed by running code.
- Checking docstring claims against behaviour.
- Anchoring only on added lines, and posting everything as one review.
- Verifying after posting that every comment landed on the right line.
