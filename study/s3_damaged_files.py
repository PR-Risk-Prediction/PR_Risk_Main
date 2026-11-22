"""
S3: damaged files for every buggy PR, and the stricter label (design Sections 3.2 and 6.6).

Reads the local PRismBench database (read only). A damaged file is a file this PR changed that a later
fix, traced back to this PR by SZZ, changed again. The stricter label keeps a buggy PR only if one of
its SZZ links passes three rules: the fix traces back into at most 10 files, the PR's commit is older
than the bug report, and the fix came within two years of the merge.

Writes:
    study/data/kafka_pr_files.csv.gz    one row per (PR, changed file): churn, damaged (1/0); not
                                        committed (23 MB), copied to the server with the graphs
    study/data/kafka_strict_label.csv   one row per PR: the three rules and strict_keep

    python study/s3_damaged_files.py
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from pymongo import MongoClient

from common import DATA, KAFKA_DB, MONGO_URI, load_split, write_csv

TWO_YEARS = timedelta(days=365.25 * 2)
MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
JIRA_DATE = re.compile(r"^(\d{1,2})/(\w{3})/(\d{2}) (\d{1,2}):(\d{2})$")


def norm(path: str) -> str:
    return (path or "").replace("\\", "/")


def ts(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def jira_ts(value) -> datetime | None:
    m = JIRA_DATE.match((value or "").strip())
    if not m:
        return None
    return datetime(2000 + int(m[3]), MONTHS[m[2]], int(m[1]), int(m[4]), int(m[5]))


def main() -> None:
    db = MongoClient(MONGO_URI)[KAFKA_DB]
    split = load_split()

    labels = {d["pr_number"]: int(bool(d.get("is_buggy")))
              for d in db.ML_Features_apache_kafka.find({"pr_number": {"$in": list(split)}}, {"pr_number": 1, "is_buggy": 1})}
    files = {}
    for d in db.PRs_With_Files_apache_kafka.find(
            {"pr_number": {"$in": list(split)}},
            {"_id": 0, "pr_number": 1, "files.filename": 1, "files.status": 1, "files.additions": 1, "files.deletions": 1}):
        files[d["pr_number"]] = d.get("files") or []

    bics = defaultdict(set)
    merged = {}
    for d in db.Buggy_PRs_apache_kafka.find({}, {"_id": 0, "pr_number": 1, "bug_introducing_commit": 1, "mergedAt": 1}):
        if d.get("bug_introducing_commit"):
            bics[d["pr_number"]].add(d["bug_introducing_commit"])
        merged[d["pr_number"]] = ts(d.get("mergedAt"))

    links = defaultdict(list)          # bug-introducing commit -> SZZ rows
    fix_files = defaultdict(set)       # fixing commit -> files it blames into
    for d in db.SZZ_KAFKA_enhanced.find({}, {"_id": 0, "bug_introducing_commit": 1, "bug_fixing_commit": 1,
                                             "issue_key": 1, "file_path": 1, "bug_introducing_date": 1,
                                             "bug_fixing_date": 1}):
        links[d["bug_introducing_commit"]].append(d)
        fix_files[d["bug_fixing_commit"]].add(norm(d.get("file_path")))
    reported = {d["issue_key"]: jira_ts(d.get("created")) for d in db.Issues_KAFKA.find({}, {"_id": 0, "issue_key": 1, "created": 1})}

    file_rows, strict_rows = [], []
    gt_counts, damaged_counts = [], []
    for n in sorted(split):
        label = labels.get(n, 0)
        pr_links = [l for c in bics.get(n, ()) for l in links.get(c, ())] if label else []
        damaged = {norm(l.get("file_path")) for l in pr_links}
        names = [norm(f.get("filename")) for f in files.get(n, [])]
        hit = damaged.intersection(names)
        for f, name in zip(files.get(n, []), names):
            add, dele = int(f.get("additions") or 0), int(f.get("deletions") or 0)
            file_rows.append({"pr_number": n, "filename": name, "status": f.get("status", ""),
                              "additions": add, "deletions": dele, "churn": add + dele,
                              "damaged": int(name in hit)})
        if label and hit:
            gt_counts.append(len(names))
            damaged_counts.append(len(hit))

        def small(l):
            return len(fix_files.get(l["bug_fixing_commit"], ())) <= 10

        def before(l):
            t, r = ts(l.get("bug_introducing_date")), reported.get(l.get("issue_key"))
            return bool(t and r and t < r)

        def within(l):
            f, m = ts(l.get("bug_fixing_date")), merged.get(n)
            return bool(f and m and f - m <= TWO_YEARS)

        strict_rows.append({
            "pr_number": n, "label": label, "has_damaged_files": int(bool(hit)),
            "small_fix": int(any(small(l) for l in pr_links)),
            "before_report": int(any(before(l) for l in pr_links)),
            "within_two_years": int(any(within(l) for l in pr_links)),
            # Clean PRs are kept as they are; a buggy PR is kept if one link passes all three rules.
            "strict_keep": 1 if not label else int(any(small(l) and before(l) and within(l) for l in pr_links)),
        })

    write_csv(DATA / "kafka_pr_files.csv.gz", file_rows,
              ["pr_number", "filename", "status", "additions", "deletions", "churn", "damaged"])
    write_csv(DATA / "kafka_strict_label.csv", strict_rows,
              ["pr_number", "label", "has_damaged_files", "small_fix", "before_report", "within_two_years", "strict_keep"])

    buggy = [r for r in strict_rows if r["label"]]
    random_hit1 = sum(d / f for d, f in zip(damaged_counts, gt_counts)) / len(gt_counts)
    print(f"buggy PRs: {len(buggy)}; with at least one damaged file: {len(gt_counts)} ({100 * len(gt_counts) / len(buggy):.1f}%)")
    print(f"median changed files {median(gt_counts)}, median damaged files {median(damaged_counts)}, "
          f"random top-1 hit rate {100 * random_hit1:.1f}%")
    for key in ("small_fix", "before_report", "within_two_years", "strict_keep"):
        kept = sum(r[key] for r in buggy)
        print(f"{key}: {kept} of {len(buggy)} ({100 * kept / len(buggy):.1f}%)")
    test_buggy = [r for r in buggy if split[r["pr_number"]] == "test"]
    print(f"test split: {len(test_buggy)} buggy, {sum(r['has_damaged_files'] for r in test_buggy)} with damaged files, "
          f"{sum(r['strict_keep'] for r in test_buggy)} kept by the stricter label")


if __name__ == "__main__":
    main()
