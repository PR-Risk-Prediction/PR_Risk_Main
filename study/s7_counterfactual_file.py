"""
S7, part 2: RQ3's counterfactual file (design Section 9.3), from RQ2's edit space E3.

For every (PR, seed) row that s7_rq3_rankers.py ranked, edit space E3's greedy search (as in
s6_rq2_search.py) moves the PR's files out one at a time: each time the file whose moving out lowers the
score most, until the flag clears or three files have moved (at least one file always stays). Its first step
is file occlusion's top file, which S7 already scored (per_file.csv), so only the second and third steps are
rebuilt here.

The counterfactual files are the files moved when the flag clears, in the order they were moved. As a
ranker they give hit@1, hit@3 and the reciprocal rank of the first damaged file within that list. A row where
three moves do not clear the flag has no counterfactual file, and counts as a miss (0) for all three. The
summary compares them with the largest file and random on the same rows, all rows and only the rows with a
counterfactual file.

Needs MongoDB and the clone, the model A runs and S7's outputs. Writes outputs/s7/A_full/counterfactual_file.csv
and counterfactual_file.md.

    python study/s7_counterfactual_file.py --limit 10 --out-name counterfactual_file_dry    # dry run
    python study/s7_counterfactual_file.py
"""

from __future__ import annotations

import argparse
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from common import OUTPUTS, bootstrap, fmt, read_csv, write_csv
from real_pr import Clone, GraphBuilder, load_records, mongo_db, split, to_data
from trained import TrainedRun, device_for, find_runs

MAX_MOVES = 3


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--s7-dir", type=Path, default=OUTPUTS / "s7" / "A_full")
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn")
    parser.add_argument("--limit", type=int, default=None, help="only the first N PRs (dry run)")
    parser.add_argument("--out-name", default="counterfactual_file")
    parser.add_argument("--no-cuda", action="store_true")
    args = parser.parse_args()
    started = time.time()

    files = defaultdict(list)                       # (seed, pr) -> [(path, damaged, churn, prob_without)]
    for r in read_csv(args.s7_dir / "per_file.csv"):
        files[(int(r["seed"]), int(r["pr_number"]))].append(
            (r["path"], int(r["damaged"]), float(r["churn"]), float(r["prob_without"])))
    s7_rows = {(int(r["seed"]), int(r["pr_number"])): r for r in read_csv(args.s7_dir / "per_pr.csv")}
    seeds = sorted({s for s, _ in files})
    runs = {r.seed: r for r in (TrainedRun(p, device_for(args.no_cuda))
                                for p in find_runs(args.gnn_dir, "A", "full", seeds))}
    prs = sorted({n for _, n in files})[: args.limit]
    db, clone = mongo_db(), Clone()
    builder = GraphBuilder(db)
    any_run = next(iter(runs.values()))

    rows = []
    for k, (n, rec, why) in enumerate(load_records(db, clone, prs), 1):
        if rec is None:
            continue
        graphs = {}                                  # moved set -> prepared graph, shared by the seeds

        def scores(run, sets):
            todo = [s for s in sets if s not in graphs]
            built = [to_data(builder.build(split(rec, sorted(s))[0])) for s in todo]
            any_run.prepare(built)
            graphs.update(zip(todo, built))
            return run.score([graphs[s] for s in sets])

        for seed in seeds:
            if (seed, n) not in files:
                continue
            run, rows_f = runs[seed], files[(seed, n)]
            paths = [f[0] for f in rows_f]
            damaged = {f[0]: f[1] for f in rows_f}
            s7 = s7_rows[(seed, n)]
            first = min(rows_f, key=lambda f: f[3])           # step 1: occlusion's top file (S7)
            moved, score = [first[0]], first[3]
            if score >= float(s7["prob"]):                    # no move lowers the score: the search stops
                moved, score = [], float(s7["prob"])
            while moved and score >= run.threshold and len(moved) < min(MAX_MOVES, len(paths) - 1):
                cands = [p for p in paths if p not in moved]
                sets = [frozenset(moved + [p]) for p in cands]
                s = scores(run, sets)
                j = int(np.argmin(s))
                if s[j] >= score:                             # no move lowers the score any further
                    break
                moved, score = moved + [cands[j]], float(s[j])
            cleared = bool(moved) and score < run.threshold
            hits = [damaged[p] for p in moved] if cleared else []
            first_hit = next((i + 1 for i, h in enumerate(hits) if h), None)
            rows.append({"seed": seed, "pr_number": n, "n_files": len(paths), "n_damaged": sum(damaged.values()),
                         "prob": s7["prob"], "cleared": int(cleared), "moves": len(moved) if cleared else "",
                         "counterfactual_files": ";".join(p.rsplit("/", 1)[-1] for p in moved) if cleared else "",
                         "cf_hit1": int(bool(hits) and hits[0] == 1), "cf_hit3": int(any(hits[:3])),
                         "cf_rr": 1.0 / first_hit if first_hit else 0.0,
                         # the same rows' values of S7's other rankers (ties broken at random there)
                         "occlusion_hit1": float(s7["occlusion_hit1"]), "largest_hit1": float(s7["largest_hit1"]),
                         "random_hit1": float(s7["random_hit1"])})
        print(f"  {k}/{len(prs)} PRs, {time.time() - started:.0f}s", flush=True)

    out = args.s7_dir / f"{args.out_name}.csv"
    write_csv(out, rows, list(rows[0]))
    lines = ["# RQ3: the counterfactual file (model A, setting full)", "",
             f"Generated by `study/s7_counterfactual_file.py` in {(time.time() - started) / 60:.1f} minutes. E3 greedy "
             f"search on the {len({r['pr_number'] for r in rows})} PRs and {len(rows)} (PR, seed) rows of S7. A row "
             "without a counterfactual within three moves counts as a miss. Intervals resample PRs.", ""]

    def ci(part, key):
        by = defaultdict(list)
        for r in part:
            by[r["pr_number"]].append(float(r[key]))
        s = np.array([sum(v) for v in by.values()])
        c = np.array([len(v) for v in by.values()], dtype=float)
        lo, hi = bootstrap(lambda idx: float(s[idx].sum() / c[idx].sum()), len(s))
        return f"{fmt(s.sum() / c.sum())} [{fmt(lo)}, {fmt(hi)}]"

    lines += ["| Rows | Count | Counterfactual found | hit@1 counterfactual file | hit@3 counterfactual file | "
              "hit@1 file occlusion | hit@1 largest file | hit@1 random |", "|---|---|---|---|---|---|---|---|"]
    for label, part in (("all rows", rows), ("rows with a counterfactual", [r for r in rows if r["cleared"]])):
        if part:
            lines.append(f"| {label} | {len(part)} | {ci(part, 'cleared')} | {ci(part, 'cf_hit1')} | "
                         f"{ci(part, 'cf_hit3')} | {ci(part, 'occlusion_hit1')} | {ci(part, 'largest_hit1')} | "
                         f"{ci(part, 'random_hit1')} |")
    moves = [r["moves"] for r in rows if r["cleared"]]
    if moves:
        lines += ["", "Moves needed when the flag clears: " +
                  ", ".join(f"{m}: {sum(1 for x in moves if x == m)}" for m in (1, 2, 3)) + "."]
    (args.s7_dir / f"{args.out_name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
