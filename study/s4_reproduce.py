"""
S4: the reproduce-the-original test, and every PR's real change (design Sections 8.3, 9.3 and 12).

Before a smaller real PR is scored (RQ2 edit space E3, RQ3 file occlusion), rebuilding the unedited PR
must reproduce its stored inputs and score exactly. For every PR of the study this script

  1. reads the PR's real change from the local clone (real_pr.py explains how its base is found),
  2. recomputes the eight PR-level inputs from it and compares them with the stored ones,
  3. rebuilds the graph from the stored documents through the graph builder and compares it with the
     stored graph, array by array, then rebuilds it once more with the eight inputs recomputed, and
     checks that the stored PR-level file list follows from the stored commits (a split rebuilds each
     part's list that way),
  4. scores the rebuilt graphs of the validation and test PRs with every trained run of model A
     (setting full) and compares them with the stored predictions,
  5. checks that every commit of the PR that changed files is stored in PRs_With_Files (merge commits
     aside), and that every file of the real change can be moved out (a commit other than a merge
     commit changes it),
  6. splits every such PR with two or more changed files once, moving its largest file out, and checks
     that the parts add up to the PR and that both graphs build.

A PR is eligible for E3 and file occlusion when all of this passes; column not_eligible gives the first
check a PR fails. The script also measures how far the stored file lists stray from the real change:
file nodes for files the PR did not change, merge commits in the PR branch, and files of the PR that
the graph lacks because their commits are missing.

Reads MongoDB (read only), the clone in repos/kafka_repo and the model A graphs. Writes:
    study/data/kafka_real_change.csv.gz   one row per (PR, changed file) of the real change; not committed
    study/data/kafka_reproduce.csv        one row per PR: anchors, checks, pollution, eligible (1/0)
    study/data/reproduce_check.md         the summary

    python study/s4_reproduce.py --limit 20      # dry run on 20 PRs; writes to study/outputs/s4_dry
    python study/s4_reproduce.py                 # all PRs
"""

from __future__ import annotations

import argparse
import random
import time
from collections import Counter
from pathlib import Path

import numpy as np

from common import DATA, GRAPHS, OUTPUTS, SEEDS, load_split, write_csv
from real_pr import (PR_NUMBERS, Clone, GraphBuilder, coverage, graph_differences, load_records, mongo_db,
                     names_by_file, numbers_match, pr_numbers, recomputed, split, to_data, union_matches)
from trained import TrainedRun, device_for, find_runs, raw_graph

SCORE_TOLERANCE = 2e-6      # stored predictions have six decimals

# The checks in order; not_eligible names the first one a PR fails.
NOT_ELIGIBLE = (
    ("resolved", "no real change in the clone"),
    ("reproduced", "inputs, graph or score not reproduced"),
    ("splittable", "one changed file"),
    ("complete", "commits that changed files are missing from PRs_With_Files"),
    ("movable", "a file cannot be moved out"),
    ("split_ok", "split check failed"),
)


def pct(a, b):
    return f"{100 * a / b:.1f}%" if b else "n/a"


def listed(prs, most=8):
    prs = sorted(prs)
    return ", ".join(map(str, prs[:most])) + (f" and {len(prs) - most} more" if len(prs) > most else "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None, help="check a fixed random sample of N PRs (dry run)")
    parser.add_argument("--prs", default=None, help="comma-separated PR numbers")
    parser.add_argument("--graph-dir", type=Path, default=GRAPHS / "kafka_A")
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn")
    parser.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    parser.add_argument("--no-score", action="store_true", help="skip step 4")
    parser.add_argument("--no-cuda", action="store_true")
    args = parser.parse_args()

    split_of = load_split()
    prs = sorted(split_of)
    if args.prs:
        prs = [int(p) for p in args.prs.split(",")]
    elif args.limit:
        random.Random(0).shuffle(prs)
        prs = sorted(prs[:args.limit])
    out_dir = DATA if not (args.limit or args.prs) else OUTPUTS / "s4_dry"
    out_dir.mkdir(parents=True, exist_ok=True)

    db = mongo_db()
    clone = Clone()
    builder = GraphBuilder(db)
    runs = []
    if not args.no_score:
        device = device_for(args.no_cuda)
        runs = [TrainedRun(p, device) for p in find_runs(args.gnn_dir, "A", "full", [int(s) for s in args.seeds.split(",")])]

    started = time.time()
    rows, change_rows, rebuilt = [], [], {}
    for i, (n, rec, why) in enumerate(load_records(db, clone, prs), 1):
        row = {"pr_number": n, "split": split_of.get(n, ""), "resolved": int(rec is not None),
               "reason": "" if rec is not None else why}
        stored = raw_graph(args.graph_dir, n) if (args.graph_dir / f"PR_{n}.pkl").is_file() else None
        if rec is None or stored is None:
            row["reason"] = row["reason"] or "no stored graph"
            row["resolved"] = 0
            rows.append(row)
            continue

        for k, f in enumerate(rec.changed):
            change_rows.append({"pr_number": n, "order": k, "path": f.path, "old_path": f.old_path or "",
                                "status": f.status, "additions": f.additions, "deletions": f.deletions})

        # 2. the eight PR-level inputs
        match = numbers_match(pr_numbers(rec.changed, rec.n_commits), rec.ml)
        row.update({f"match_{k}": int(v) for k, v in match.items()})
        row["numbers_match"] = int(all(match.values()))

        # 3. the graph, from the stored documents, then with the eight inputs recomputed
        g0 = builder.build(rec)
        d0 = graph_differences(g0, stored) if g0 is not None else ["build failed"]
        row["graph_identical"], row["graph_diff"] = int(not d0), ";".join(d0)
        d1 = graph_differences(builder.build(recomputed(rec)), stored) if row["numbers_match"] else ["inputs differ"]
        row["recomputed_identical"] = int(not d1)
        # the stored PR-level file list must follow from the stored commits, since each part's is rebuilt so
        row["union_matches"] = int(union_matches(rec.raw))
        if g0 is not None and row["split"] in ("val", "test"):
            rebuilt[n] = g0

        # how far the stored file list strays from the real change (a renamed file counts under all its names)
        by_file = names_by_file(rec)
        real = set().union(*by_file.values())
        names = list(stored["file"]["filenames"])
        fx = np.asarray(stored["file"]["x"], dtype=float)
        outside = np.array([name not in real for name in names], dtype=bool)
        churn = fx[:, 0] + fx[:, 1] if fx.size else np.zeros(0)
        row.update({"base": rec.base, "head": rec.head, "n_commits": rec.n_commits,
                    "merge_commits": len(rec.merges),
                    "real_files": len(rec.changed), "real_churn": sum(f.churn for f in rec.changed),
                    "graph_files": len(names), "graph_files_outside": int(outside.sum()),
                    "graph_churn": int(churn.sum()), "graph_churn_outside": int(churn[outside].sum())})

        # 5. commits missing from PRs_With_Files, and files that cannot be moved out
        kinds = Counter(coverage(rec, by_file).values())
        row.update({"recorded_commits": len(rec.raw.get("commits") or []), "unrecorded_commits": len(rec.unrecorded),
                    "lost_commits": len(rec.lost), "real_files_absent": kinds["absent"],
                    "unmovable_files": kinds["merge only"] + kinds["absent"]})
        row["complete"] = int(not rec.lost)
        row["movable"] = int(row["unmovable_files"] == 0)

        # 6. one split: the largest file of the real change moves out
        row["splittable"] = int(len(rec.changed) >= 2)
        if row["splittable"] and row["complete"] and row["movable"]:
            largest = max(rec.changed, key=lambda f: (f.churn, f.path))
            problems = []
            try:
                remaining, moved = split(rec, [largest.path])
            except ValueError as e:
                problems.append(f"cannot split: {e}")
            if not problems:
                if remaining.ml["total_churn"] + moved.ml["total_churn"] != pr_numbers(rec.changed, 0)["total_churn"]:
                    problems.append("churn does not add up")
                if not 1 <= moved.n_commits or remaining.n_commits > rec.n_commits:
                    problems.append("commit counts")
                gr, gm = builder.build(remaining), builder.build(moved)
                if gr is None or gm is None or to_data(gr) is None or to_data(gm) is None:
                    problems.append("a part does not build")
                elif g0 is not None and set(gr["file"]["filenames"]) | set(gm["file"]["filenames"]) != \
                        set(g0["file"]["filenames"]):
                    # a moved file can also stay in the remaining part through a merge commit
                    problems.append("file nodes do not add up")
            row["split_ok"], row["split_problem"] = int(not problems), ";".join(problems)
        rows.append(row)
        if i % 200 == 0:
            print(f"{i}/{len(prs)} PRs, {time.time() - started:.0f}s", flush=True)

    # 4. scores of the rebuilt validation and test graphs
    worst = {}
    for run in runs:
        prs_scored = sorted(rebuilt)
        datas = [to_data(rebuilt[n]) for n in prs_scored]
        keep = [(n, d) for n, d in zip(prs_scored, datas) if d is not None]
        run.prepare([d for _, d in keep])
        probs = run.score([d for _, d in keep])
        stored_probs = {int(p): float(q) for part in ("val", "test")
                        for p, q in zip(run.predictions[part]["pr"], run.predictions[part]["prob"])}
        for (n, _), p in zip(keep, probs):
            if n in stored_probs:
                worst[n] = max(worst.get(n, 0.0), abs(float(p) - stored_probs[n]))
    for row in rows:
        n = row["pr_number"]
        if n in worst:
            row["score_max_diff"] = f"{worst[n]:.2e}"
            row["score_reproduced"] = int(worst[n] <= SCORE_TOLERANCE)
        reproduced = bool(row.get("resolved") and row.get("numbers_match") and row.get("graph_identical")
                          and row.get("recomputed_identical") and row.get("union_matches")
                          and row.get("score_reproduced", 1))
        row["reproduced"] = int(reproduced)
        failed = next((why for key, why in NOT_ELIGIBLE if not row.get(key)), "")
        row["eligible"], row["not_eligible"] = int(not failed), failed

    fields = (["pr_number", "split", "resolved", "reason", "numbers_match"] + [f"match_{k}" for k in PR_NUMBERS] +
              ["graph_identical", "graph_diff", "recomputed_identical", "union_matches", "score_max_diff", "score_reproduced",
               "reproduced", "splittable", "complete", "movable", "split_ok", "split_problem", "eligible", "not_eligible",
               "n_commits", "recorded_commits", "unrecorded_commits", "lost_commits", "merge_commits",
               "real_files", "real_files_absent", "unmovable_files", "real_churn", "graph_files", "graph_files_outside",
               "graph_churn", "graph_churn_outside", "base", "head"])
    write_csv(out_dir / "kafka_reproduce.csv", rows, fields)
    write_csv(out_dir / "kafka_real_change.csv.gz", change_rows,
              ["pr_number", "order", "path", "old_path", "status", "additions", "deletions"])
    summary = summarise(rows, runs, time.time() - started)
    (out_dir / "reproduce_check.md").write_text(summary, encoding="utf-8")
    print(summary)
    print(f"Wrote {out_dir / 'kafka_reproduce.csv'}, kafka_real_change.csv.gz and reproduce_check.md")


def summarise(rows, runs, seconds) -> str:
    n = len(rows)
    ok = [r for r in rows if r.get("resolved")]
    reasons = Counter(r["reason"] for r in rows if not r.get("resolved"))
    count = lambda key, rs=ok: sum(int(r.get(key) or 0) for r in rs)
    lines = ["# S4: the reproduce-the-original test", "",
             f"Generated by `study/s4_reproduce.py` on {n} PRs in {seconds / 60:.1f} minutes. A PR's real change is "
             "the diff from its base to its head in the local clone (`study/real_pr.py`).", "",
             "## Checks", "", "| Check | PRs passing | Of |", "|---|---|---|",
             f"| Real change found in the clone | {len(ok)} | {n} |",
             f"| All eight PR-level inputs reproduced | {count('numbers_match')} | {len(ok)} |",
             f"| Graph rebuilt from the stored documents is identical | {count('graph_identical')} | {len(ok)} |",
             f"| Graph identical with the eight inputs recomputed | {count('recomputed_identical')} | {len(ok)} |",
             f"| Stored file list rebuilt from the stored commits | {count('union_matches')} | {len(ok)} |"]
    scored = [r for r in ok if "score_reproduced" in r]
    if scored:
        worst = max(float(r["score_max_diff"]) for r in scored)
        lines.append(f"| Score reproduced by all {len(runs)} runs of model A (validation and test PRs) | "
                     f"{count('score_reproduced', scored)} | {len(scored)} |")
    complete = [r for r in ok if r.get("complete")]
    split_rows = [r for r in ok if "split_ok" in r]
    lines += [f"| Every commit that changed files is in PRs_With_Files (merge commits aside) | {count('complete')} | {len(ok)} |",
              f"| Every file of the real change can be moved out | {count('movable', complete)} | {len(complete)} of those |",
              f"| Split check (largest file moved out) | {count('split_ok', split_rows)} | {len(split_rows)} of those with "
              "two or more files |",
              f"| **Eligible for E3 and file occlusion** | **{count('eligible')}** | {n} |", ""]
    if scored:
        lines += [f"Largest score difference over all runs and PRs: {worst:.1e}.", ""]
    by_split = Counter(r["split"] for r in rows if r.get("eligible"))
    totals = Counter(r["split"] for r in rows)
    lines += ["Eligible PRs by split: " + ", ".join(f"{s} {by_split[s]} of {totals[s]}" for s in ("train", "val", "test")) + ".", ""]
    failed = Counter(r.get("not_eligible") for r in rows if not r.get("eligible"))
    if failed:
        lines += ["Why PRs are not eligible (the first check each PR fails):", "", "| Reason | PRs |", "|---|---|"]
        lines += [f"| {why} | {failed[why]} |" for _, why in NOT_ELIGIBLE if failed[why]] + [""]
    if reasons:
        lines += ["Why a real change was not found:", ""] + [f"- {k}: {v}" for k, v in reasons.most_common()] + [""]
    misses = {k: [r["pr_number"] for r in ok if not r.get(f"match_{k}")] for k in PR_NUMBERS}
    if any(misses.values()):
        lines += ["PR-level inputs that did not reproduce: " + ", ".join(
            f"{k} {len(v)} (PR {listed(v)})" for k, v in misses.items() if v) + ".", ""]
    diffs = Counter(d for r in ok for d in (r.get("graph_diff") or "").split(";") if d)
    if diffs:
        lines += ["Graph differences from the stored documents: " + ", ".join(f"{k} {v}" for k, v in diffs.most_common()) + ".", ""]
    unmovable = [r["pr_number"] for r in complete if not r.get("movable")]
    if unmovable:
        lines += [f"PRs with a file that cannot be moved out: PR {listed(unmovable)}.", ""]
    problems = {}
    for r in split_rows:
        for p in (r.get("split_problem") or "").split(";"):
            if p:
                problems.setdefault(p.split(":")[0], []).append(r["pr_number"])
    if problems:
        lines += ["Split check problems: " + ", ".join(f"{k} {len(v)} (PR {listed(v)})" for k, v in problems.items()) + ".", ""]

    outside = [r for r in ok if r["graph_files_outside"] > 0]
    merges = [r for r in ok if r["merge_commits"] > 0]
    gf, rf = np.array([r["graph_files"] for r in ok]), np.array([r["real_files"] for r in ok])
    go = np.array([r["graph_files_outside"] for r in ok])
    gc, gco = sum(r["graph_churn"] for r in ok), sum(r["graph_churn_outside"] for r in ok)
    go_merge = sum(r["graph_files_outside"] for r in merges)
    unrec = [r for r in ok if r["unrecorded_commits"] > 0]
    lost = [r for r in ok if r["lost_commits"] > 0]
    absent = [r for r in ok if r["real_files_absent"] > 0]
    lines += ["## How far the stored file lists stray from the real change", "",
              "The graph's file nodes come from PRs_With_Files, the union of every stored commit's files. A renamed "
              "file counts as inside the real change under every name it had in the PR.", "",
              "| Measure | Value |", "|---|---|",
              f"| PRs whose graph holds files the PR did not change | {len(outside)} of {len(ok)} ({pct(len(outside), len(ok))}) |",
              f"| PRs whose branch has merge commits | {len(merges)} ({pct(len(merges), len(ok))}) |",
              f"| Of the PRs with outside files, those with merge commits | {sum(1 for r in outside if r['merge_commits'] > 0)} |",
              f"| File nodes, median per PR: graph / real change | {np.median(gf):.0f} / {np.median(rf):.0f} |" if len(ok) else "",
              f"| File nodes outside the real change, all PRs | {int(go.sum())} of {int(gf.sum())} ({pct(go.sum(), gf.sum())}) |",
              f"| Of those, in PRs with merge commits | {go_merge} ({pct(go_merge, go.sum())}) |",
              f"| Most outside files in one PR | {int(go.max()) if len(go) else 0} |",
              f"| Lines on file nodes outside the real change | {pct(gco, gc)} of all file-node lines |",
              f"| PRs whose stored commits lack commits of the PR | {len(unrec)} ({sum(r['unrecorded_commits'] for r in unrec)} "
              f"of {sum(r['n_commits'] for r in ok)} commits) |",
              f"| Of them, missing commits that changed files (merge commits aside) | {len(lost)} PRs, "
              f"{sum(r['lost_commits'] for r in lost)} commits |",
              f"| PRs whose graph has no node for a file the PR changed | {len(absent)} PRs, "
              f"{sum(r['real_files_absent'] for r in absent)} files |", ""]
    for s in ("train", "val", "test"):
        part = [r for r in ok if r["split"] == s]
        if part:
            k = sum(1 for r in part if r["graph_files_outside"] > 0)
            lines.append(f"- {s}: {k} of {len(part)} PRs ({pct(k, len(part))}) hold files outside the real change")
    return "\n".join(line for line in lines if line is not None) + "\n"


if __name__ == "__main__":
    main()
