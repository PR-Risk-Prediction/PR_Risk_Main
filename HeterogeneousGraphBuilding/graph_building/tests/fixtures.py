"""
Fixture documents shaped like the PRismBench collections, for building small graphs without MongoDB.

PR 101 has three commits by two authors: an edit, a rename (B.java to C.java) and a removal. Bob's
history comes from his earlier PR 90, so the author extractor's history query is exercised.
"""

from __future__ import annotations

import copy

OWNER, REPO_NAME = "apache", "kafka"

PR_FEATURES = {
    "pr_number": 101, "pr_created_at": "2020-01-10T00:00:00Z", "is_buggy": 1,
    "total_churn": 57, "num_commits": 3, "test_inclusion": True, "test_churn": 12,
    "test_files_count": 1, "test_to_src_ratio": 0.27, "src_churn": 45, "src_files_count": 3,
    "title_word_count": 7, "description_word_count": 42, "readability_cli": 9.5,
    "technical_keyword_count": 3, "bug_fix": False,
    "author_login": "hash_alice", "author_prior_prs_in_project": 4, "author_prior_buggy_prs": 1,
    "author_prior_non_buggy_prs": 3, "author_prior_bug_rate": 0.25, "author_prior_avg_pr_size": 120.0,
    "author_is_core_contributor": False, "author_is_first_pr": False,
}

OLDER_FEATURES = {
    "pr_number": 90, "pr_created_at": "2019-12-01T00:00:00Z", "is_buggy": 0, "total_churn": 10,
    "num_commits": 1, "author_login": "hash_bob", "author_prior_prs_in_project": 7,
    "author_prior_buggy_prs": 2, "author_prior_non_buggy_prs": 5, "author_prior_bug_rate": 0.29,
    "author_prior_avg_pr_size": 80.0, "author_is_core_contributor": True, "author_is_first_pr": False,
}


def _row(filename, status, additions, deletions, previous=None):
    row = {"filename": filename, "status": status, "additions": additions, "deletions": deletions,
           "changes": additions + deletions, "patch": f"@@ {filename} @@"}
    if previous:
        row["previous_filename"] = previous
    return row


COMMITS = [
    {"sha": "a" * 40, "author_name": "Alice", "author_email": "alice@example.org",
     "date": "2020-01-08T10:00:00Z", "message": "Edit A", "additions": 10, "deletions": 2, "total": 12,
     "files": [_row("src/main/java/A.java", "modified", 8, 2),
               _row("src/test/java/ATest.java", "added", 2, 0)]},
    {"sha": "b" * 40, "author_name": "Bob", "author_email": "bob@example.org",
     "date": "2020-01-09T10:00:00Z", "message": "Rename B", "additions": 30, "deletions": 5, "total": 35,
     "files": [_row("src/main/java/C.java", "renamed", 30, 5, previous="src/main/java/B.java")]},
    {"sha": "c" * 40, "author_name": "Alice", "author_email": "alice@example.org",
     "date": "2020-01-09T12:00:00Z", "message": "Remove docs", "additions": 3, "deletions": 7, "total": 10,
     "files": [_row("docs/old.md", "removed", 0, 7),
               _row("src/main/java/A.java", "modified", 3, 0)]},
]

PR_RAW = {
    "pr_number": 101, "author": "alice", "createdAt": "2020-01-10T00:00:00Z",
    "commits": COMMITS,
    "files": [
        _row("src/main/java/A.java", "modified", 11, 2),
        _row("src/test/java/ATest.java", "added", 2, 0),
        _row("src/main/java/C.java", "renamed", 30, 5, previous="src/main/java/B.java"),
        _row("docs/old.md", "removed", 0, 7),
    ],
}

PRS = [
    {"pr_number": 90, "author": "bob", "createdAt": "2019-12-01T00:00:00Z",
     "commits": [{"sha": "9" * 40, "author_name": "Bob", "author_email": "bob@example.org"}]},
    {"pr_number": 101, "author": "alice", "createdAt": "2020-01-10T00:00:00Z",
     "commits": [{"sha": c["sha"], "author_name": c["author_name"], "author_email": c["author_email"]}
                 for c in COMMITS]},
]


def collections():
    """Fresh copies of the collections a build of PR 101 reads."""
    return {
        f"ML_Features_{OWNER}_{REPO_NAME}": [copy.deepcopy(PR_FEATURES), copy.deepcopy(OLDER_FEATURES)],
        f"PRs_With_Files_{OWNER}_{REPO_NAME}": [copy.deepcopy(PR_RAW)],
        f"PRs_{OWNER}_{REPO_NAME}": copy.deepcopy(PRS),
    }
