"""
S0: freeze the time-ordered Kafka split (design Section 6.1).

Reads the local PRismBench database (read only). Keeps the Kafka PRs that have file-level data and a
label, orders them by creation time (ties by PR number), and cuts them 70 / 10 / 20 into train,
validation and test. Writes:

    study/splits/apache_kafka/{train,val,test}.csv   the frozen PR lists, read by every experiment
    study/data/kafka_prs.csv                          one row per PR: split, label, size, author group

The split is written once. Re-running checks that the database still gives the same lists and stops
if it does not, unless --force is given.

    python study/s0_freeze_split.py

The same rule makes the split of any repository in the corpus, for the whole-dataset model of the CF
study (Stage 3). A split root other than study/splits keeps the frozen Kafka split above untouched, and
the per-PR table then goes beside the split as prs.csv:

    python study/s0_freeze_split.py --db-name prrisk_camel --repo-name camel --split-root study/splits_prrisk
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from pymongo import MongoClient

from pathlib import Path

from common import DATA, KAFKA_DB, MONGO_URI, SPLIT_ROOT, read_csv, write_csv


def fetch_rows(db, repo_owner: str = "apache", repo_name: str = "kafka") -> list:
    n_files = {
        d["pr_number"]: d["n"]
        for d in db[f"PRs_With_Files_{repo_owner}_{repo_name}"].aggregate([
            {"$project": {"_id": 0, "pr_number": 1, "n": {"$size": {"$ifNull": ["$files", []]}}}}
        ])
    }
    fields = {
        "_id": 0, "pr_number": 1, "is_buggy": 1, "pr_created_at": 1, "total_churn": 1,
        "src_churn": 1, "num_commits": 1, "author_login": 1, "author_prior_prs_in_project": 1,
        "author_prior_buggy_prs": 1, "author_prior_non_buggy_prs": 1, "author_prior_bug_rate": 1,
        "author_is_core_contributor": 1, "description_word_count": 1, "bug_fix": 1,
    }
    rows = []
    for d in db[f"ML_Features_{repo_owner}_{repo_name}"].find({}, fields):
        n = d.get("pr_number")
        if n is None or n_files.get(n, 0) == 0 or not d.get("pr_created_at"):
            continue
        if not isinstance(d.get("is_buggy"), bool):
            continue
        rows.append({
            "pr_number": int(n),
            "created_at": d["pr_created_at"],
            "label": int(d["is_buggy"]),
            "total_churn": int(d.get("total_churn") or 0),
            "src_churn": int(d.get("src_churn") or 0),
            "n_files": int(n_files[n]),
            "num_commits": int(d.get("num_commits") or 0),
            "author_login": d.get("author_login") or "",
            "author_prior_prs": int(d.get("author_prior_prs_in_project") or 0),
            "first_time": int((d.get("author_prior_prs_in_project") or 0) == 0),
            # Further process inputs, for error rates by process profile (evaluate.py).
            "author_prior_labelled": int((d.get("author_prior_buggy_prs") or 0) + (d.get("author_prior_non_buggy_prs") or 0)),
            "author_prior_bug_rate": float(d.get("author_prior_bug_rate") or 0.0),
            "core_contributor": int(bool(d.get("author_is_core_contributor"))),
            "description_words": int(d.get("description_word_count") or 0),
            "bug_fix": int(bool(d.get("bug_fix"))),
        })
    rows.sort(key=lambda r: (r["created_at"], r["pr_number"]))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="overwrite a frozen split that differs")
    parser.add_argument("--db-name", default=KAFKA_DB, help="the corpus database (read only)")
    parser.add_argument("--repo-owner", default="apache")
    parser.add_argument("--repo-name", default="kafka")
    parser.add_argument("--mongo-uri", default=MONGO_URI)
    parser.add_argument("--split-root", type=Path, default=SPLIT_ROOT,
                        help="the split goes to <split root>/<owner>_<repo>/ (default study/splits)")
    parser.add_argument("--table", type=Path, default=None,
                        help="the per-PR table (default: study/data/kafka_prs.csv for the frozen Kafka split, "
                             "else prs.csv beside the split)")
    args = parser.parse_args()

    split_dir = args.split_root / f"{args.repo_owner}_{args.repo_name}"
    frozen_kafka = (args.db_name == KAFKA_DB and args.repo_owner == "apache" and args.repo_name == "kafka"
                    and args.split_root.resolve() == SPLIT_ROOT.resolve())
    table = args.table or (DATA / "kafka_prs.csv" if frozen_kafka else split_dir / "prs.csv")
    name = f"{args.repo_owner}/{args.repo_name}"

    rows = fetch_rows(MongoClient(args.mongo_uri)[args.db_name], args.repo_owner, args.repo_name)
    if not rows:
        print(f"No {name} PR in {args.db_name} has both file data and a label. Nothing was written.")
        return 1
    n = len(rows)
    cut_val, cut_test = int(0.7 * n), int(0.8 * n)
    for i, r in enumerate(rows):
        r["split"] = "train" if i < cut_val else ("val" if i < cut_test else "test")

    new_lists = {s: [r["pr_number"] for r in rows if r["split"] == s] for s in ("train", "val", "test")}
    existing = {}
    for s in ("train", "val", "test"):
        path = split_dir / f"{s}.csv"
        if path.is_file():
            existing[s] = [int(r["pr_number"]) for r in read_csv(path)]
    if existing and existing != new_lists and not args.force:
        print("The frozen split differs from what the database gives now. Nothing was written.")
        for s in ("train", "val", "test"):
            print(f"  {s}: frozen {len(existing.get(s, []))}, database {len(new_lists[s])}")
        print("Find out why before re-freezing; every result so far used the frozen lists. --force overwrites.")
        return 1

    for s in ("train", "val", "test"):
        write_csv(split_dir / f"{s}.csv",
                  ({"pr_number": r["pr_number"], "created_at": r["created_at"], "label": r["label"]}
                   for r in rows if r["split"] == s),
                  ["pr_number", "created_at", "label"])
    write_csv(table, rows,
              ["pr_number", "created_at", "split", "label", "total_churn", "src_churn", "n_files",
               "num_commits", "author_login", "author_prior_prs", "first_time", "author_prior_labelled",
               "author_prior_bug_rate", "core_contributor", "description_words", "bug_fix"])

    print(f"{name} PRs with files and a label ({args.db_name}): {n}")
    for s in ("train", "val", "test"):
        part = [r for r in rows if r["split"] == s]
        buggy = sum(r["label"] for r in part)
        first = sum(r["first_time"] for r in part)
        print(f"  {s:5s} {len(part):5d} PRs, {part[0]['created_at'][:10]} to {part[-1]['created_at'][:10]}, "
              f"buggy {100 * buggy / len(part):.1f}%, first-time authors {100 * first / len(part):.1f}%")
    years = Counter(r["created_at"][:4] for r in rows)
    print("PRs per year: " + ", ".join(f"{y} {c}" for y, c in sorted(years.items())))
    print(f"Wrote {split_dir} and {table}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
