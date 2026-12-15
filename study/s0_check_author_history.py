"""
S0 check: is the author history computed only from what was known before the PR? (Section 6.1)

The seven author-history inputs come from FeatureExtraction/comprehensive_feature_extractor.py. It
counts the author's PRs created before this one, and among them those found in Buggy_PRs and
NonBuggy_PRs. That filters PRs by creation time only. A prior PR's label may not have been known
yet: its bug may be fixed after the PR being scored, and a PR only counts as clean after two years.

This script recomputes the counts from the database (read only) and measures:
  1. whether the stored counts match a recount from earlier PRs;
  2. whether the stored counts are consistent (buggy + clean should not exceed prior PRs);
  3. how many counted labels were not yet knowable when the PR was created.

Writes study/data/author_history_check.md and study/data/author_history_check.csv.

    python study/s0_check_author_history.py
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np
from pymongo import MongoClient
from sklearn.metrics import roc_auc_score

from common import DATA, KAFKA_DB, MONGO_URI, load_split, write_csv

TWO_YEARS = timedelta(days=730)


def ts(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def main() -> None:
    db = MongoClient(MONGO_URI)[KAFKA_DB]
    split = load_split()

    by_author = defaultdict(list)       # raw login -> sorted creation times of all PRs
    raw_author = {}
    for d in db.PRs_apache_kafka.find({}, {"_id": 0, "pr_number": 1, "author": 1, "createdAt": 1}):
        t = ts(d.get("createdAt"))
        if d.get("author") and t:
            by_author[d["author"]].append(t)
            raw_author[d["pr_number"]] = d["author"]
    for times in by_author.values():
        times.sort()

    first_fix = {}
    for d in db.SZZ_KAFKA_enhanced.find({}, {"_id": 0, "bug_introducing_commit": 1, "bug_fixing_date": 1}):
        t = ts(d.get("bug_fixing_date"))
        c = d.get("bug_introducing_commit")
        if c and t and (c not in first_fix or t < first_fix[c]):
            first_fix[c] = t

    buggy_by_author = defaultdict(list)     # login -> [(created, first fix or None)]
    for d in db.Buggy_PRs_apache_kafka.find({}, {"_id": 0, "author": 1, "createdAt": 1, "bug_introducing_commit": 1}):
        t = ts(d.get("createdAt"))
        if d.get("author") and t:
            buggy_by_author[d["author"]].append((t, first_fix.get(d.get("bug_introducing_commit"))))
    clean_by_author = defaultdict(list)     # login -> [(created, merged)]
    for d in db.NonBuggy_PRs_apache_kafka.find({}, {"_id": 0, "author": 1, "createdAt": 1, "mergedAt": 1}):
        t = ts(d.get("createdAt"))
        if d.get("author") and t:
            clean_by_author[d["author"]].append((t, ts(d.get("mergedAt"))))

    fields = {"_id": 0, "pr_number": 1, "pr_created_at": 1, "is_buggy": 1,
              "author_prior_prs_in_project": 1, "author_prior_buggy_prs": 1,
              "author_prior_non_buggy_prs": 1, "author_prior_bug_rate": 1}
    rows = []
    for d in db.ML_Features_apache_kafka.find({"pr_number": {"$in": list(split)}}, fields):
        n = d["pr_number"]
        t = ts(d.get("pr_created_at"))
        login = raw_author.get(n)
        if t is None or login is None:
            continue
        prior_prs = bisect_left(by_author[login], t)
        prior_buggy = [(c, f) for c, f in buggy_by_author[login] if c < t]
        prior_clean = [(c, m) for c, m in clean_by_author[login] if c < t]
        buggy_unknown = sum(1 for _, f in prior_buggy if f is None or f >= t)
        clean_unknown = sum(1 for _, m in prior_clean if m is None or m + TWO_YEARS > t)
        known_buggy = len(prior_buggy) - buggy_unknown
        known_clean = len(prior_clean) - clean_unknown
        rows.append({
            "pr_number": n,
            "split": split[n],
            "label": int(bool(d.get("is_buggy"))),
            "stored_prior_prs": int(d.get("author_prior_prs_in_project") or 0),
            "recount_prior_prs": prior_prs,
            "stored_prior_buggy": int(d.get("author_prior_buggy_prs") or 0),
            "recount_prior_buggy": len(prior_buggy),
            "stored_prior_clean": int(d.get("author_prior_non_buggy_prs") or 0),
            "recount_prior_clean": len(prior_clean),
            "stored_bug_rate": float(d.get("author_prior_bug_rate") or 0.0),
            "buggy_not_yet_known": buggy_unknown,
            "clean_not_yet_known": clean_unknown,
            "knowable_bug_rate": (known_buggy / (known_buggy + known_clean)) if (known_buggy + known_clean) else 0.0,
        })
    rows.sort(key=lambda r: r["pr_number"])
    write_csv(DATA / "author_history_check.csv", rows, list(rows[0]))

    def share(pred, subset=None) -> str:
        part = [r for r in rows if subset is None or r["split"] == subset]
        return f"{sum(1 for r in part if pred(r))} of {len(part)} ({100 * sum(1 for r in part if pred(r)) / len(part):.1f}%)"

    labels = np.array([r["label"] for r in rows])
    auc_stored = roc_auc_score(labels, [r["stored_bug_rate"] for r in rows])
    auc_known = roc_auc_score(labels, [r["knowable_bug_rate"] for r in rows])
    total_counted = sum(r["stored_prior_buggy"] + r["stored_prior_clean"] for r in rows)
    lines = [
        "# Author history check (S0)",
        "",
        f"Generated by `study/s0_check_author_history.py` from `{KAFKA_DB}` (read only), on the "
        f"{len(rows)} PRs of the frozen split.",
        "",
        "| Check | Result |",
        "|---|---|",
        f"| Stored prior PR count equals a recount of earlier PRs by the same author | {share(lambda r: r['stored_prior_prs'] == r['recount_prior_prs'])} |",
        f"| Stored prior buggy count equals a recount from Buggy_PRs | {share(lambda r: r['stored_prior_buggy'] == r['recount_prior_buggy'])} |",
        f"| Stored prior clean count equals a recount from NonBuggy_PRs | {share(lambda r: r['stored_prior_clean'] == r['recount_prior_clean'])} |",
        f"| Author has earlier PRs but stored buggy + clean is 0 | {share(lambda r: r['stored_prior_prs'] > 0 and r['stored_prior_buggy'] + r['stored_prior_clean'] == 0)} |",
        f"| Stored buggy + clean exceeds stored prior PRs | {share(lambda r: r['stored_prior_buggy'] + r['stored_prior_clean'] > r['stored_prior_prs'])} |",
        f"| At least one earlier PR counted as buggy whose bug was fixed only after this PR was created | {share(lambda r: r['buggy_not_yet_known'] > 0)} |",
        f"| At least one earlier PR counted as clean that was less than two years past its merge | {share(lambda r: r['clean_not_yet_known'] > 0)} |",
        f"| Same, test split only (buggy / clean) | {share(lambda r: r['buggy_not_yet_known'] > 0, 'test')} / {share(lambda r: r['clean_not_yet_known'] > 0, 'test')} |",
        "",
        f"Labels counted in the recount that were not yet knowable: "
        f"{sum(r['buggy_not_yet_known'] for r in rows)} buggy and {sum(r['clean_not_yet_known'] for r in rows)} clean, "
        f"against {total_counted} labels in the stored counts.",
        "",
        f"ROC-AUC of the stored prior bug rate on its own, all {len(rows)} PRs: {auc_stored:.3f}. "
        f"Of a bug rate computed only from labels known at the time: {auc_known:.3f}.",
        "",
        "Reading: a stored count that uses labels not yet known lets the model learn from the future. "
        "If the two ROC-AUC values differ clearly, the author-history inputs carry leaked information, "
        "and RQ1 must report the author-history results with that caveat or with the knowable version.",
    ]
    (DATA / "author_history_check.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
