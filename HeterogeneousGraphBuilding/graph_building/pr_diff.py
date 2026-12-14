"""
One file's diff in a pull request, as the text the code embedding reads (Stage 3 CF study).

The build (`pr_graph.build_pr_graph` with text embeddings) and the counterfactual edits of the CF study
both call `file_diff`, so a file that is not edited re-embeds to exactly what was built.

The diff runs from the PR's base to its head, the real change, so a file edited in several commits gets
one diff of the whole PR's change. The stored rows of `PRs_With_Files` hold one commit's diff instead
(KNOWN_ISSUES.md issue 29). The format is GitHub's per-file `patch`: hunks with their `@@` headers and
no file header lines, which the seniors' `clean_code_patch` reads. Python's difflib makes it, so it
does not depend on the installed git.
"""

from __future__ import annotations

import difflib
from typing import Optional

CONTEXT = 3
DIFF_ID = "difflib unified diff, 3 context lines, no file headers"
# git's own test for binary content: a NUL byte in the first 8000 bytes.
BINARY_PROBE = 8000


def decode(blob: Optional[bytes]) -> Optional[str]:
    """The text of a blob: '' for a side that does not exist, None for a binary file."""
    if blob is None:
        return ""
    if b"\0" in blob[:BINARY_PROBE]:
        return None
    return blob.decode("utf-8", errors="replace")


def file_diff(base_text: Optional[str], head_text: Optional[str], context: int = CONTEXT) -> str:
    """
    The unified diff from `base_text` to `head_text` in GitHub's patch format. An added file diffs from
    '' and a removed one to ''. Returns '' when nothing changed or when either side is binary (None).
    """
    if base_text is None or head_text is None:
        return ""
    lines = list(difflib.unified_diff(base_text.splitlines(), head_text.splitlines(), n=context, lineterm=""))
    # difflib starts with the two file header lines when anything changed. Only those are dropped: a body
    # line can also begin with "--- " or "+++ " (a removed "-- comment", an added "++ x").
    return "\n".join(lines[2:])


def embeddable(diff: str) -> str:
    """
    The text the seniors' file encoder is given for a diff: the diff itself, or '' when their cleaning
    leaves nothing of it. That happens when a diff only adds or removes blank lines, or adds a file holding
    one newline. Their CodeBERT call refuses blank text, which would fail the whole PR, while '' gets the
    zero embedding they give a file without a patch. The build and the CF edits both use this rule.
    """
    # Imported here: clean_text loads torch, and file_diff alone should not need it.
    from text_embedding.clean_text import clean_code_patch
    return diff if diff and clean_code_patch(diff).strip() else ""
