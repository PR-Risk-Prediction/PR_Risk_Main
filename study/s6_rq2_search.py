"""
S6: RQ2, what do the current model's counterfactuals change? (design Section 8)

For 200 test PRs that model A flags, 100 buggy (flagged correctly) and 100 clean (flagged wrongly), 25 of
each per size quartile (small PRs are rarely flagged, so where a quartile has too few, the rest come evenly
from the other quartiles), the same search looks for the smallest change that clears the flag, under three
sets of rules (edit spaces):

  E1 anything        any input number of the PR's nodes (PR, authors, commits, files) set to a value seen
                     in training, or any link between two of its nodes removed, as published graph
                     counterfactual methods do
  E2 changeable      only the numbers a developer could change: the size, tests and PR text groups. Author
                     history, timing, intent, change shape and file types stay as they are, and no link is
                     removed
  E3 real smaller    only real versions of the PR: the whole change to up to three files moved into a PR of
                     its own, with every input of both parts rebuilt (real_pr.split). The moved part is
                     scored too: if it is flagged in turn, the concern travelled with those files

Each space runs two searches, each with a budget of 2,000 model calls per PR:

  greedy   try every single allowed change, keep the one that lowers the score most, and repeat, up to
           three changes. It stops at the first flip, or when no change lowers the score. When a step has
           more changes than the budget left, it tries a random part of them
  random   try random sets of one to three allowed changes until the budget runs out, and keep the
           smallest set that flips (ties: the lowest score). For E3, when every set fits in the budget,
           every set is tried

A number is tried at the 10th, 30th, 50th, 70th and 90th percentile of its values in the training
graphs, and a yes-or-no number is flipped. A model call scores one changed graph. An E3 call also rebuilds
the smaller PR. A search also stops after --max-seconds, so a few very large PRs cannot hold up the run.

Measured for every counterfactual (design Section 8.5):

  what changed     the feature groups its changes touch, removed links, or moved files
  consistency      rules every real PR obeys, such as "PR churn is test churn plus source churn" and "the
                   prior bug rate is prior buggy PRs over prior labelled PRs". A rule counts as broken only
                   if the original PR obeyed it
  realisable       no rule broken, and only numbers of the size, tests and text groups changed (E1, E2).
                   E3 is realisable by construction
  size-driven      the flip disappears when the PR's churn (total, test and source) is held at its
                   original value

Model A, setting full, one frozen run (seed 42 by default). PRs come only from those S4 found eligible,
so that the same PRs go through all three spaces. Needs MongoDB and the clone (E3 rebuilds smaller PRs).

Writes outputs/s6/<config>_<setting>_seed<N>/: results.csv (one row per PR, space and search), edits.csv
(every counterfactual in words, for the blind rating in S8) and summary.md.

    python study/s6_rq2_search.py --limit 20 --out study/outputs/s6_dry      # dry run, never reported
    python study/s6_rq2_search.py                                           # 200 PRs
"""

from __future__ import annotations

import argparse
import itertools
import time
from collections import Counter
from math import comb
from pathlib import Path

import numpy as np
import torch

from common import DATA, OUTPUTS, bootstrap, fmt, load_pr_table, read_csv, size_quartiles, write_csv
from real_pr import Clone, GraphBuilder, load_records, mongo_db, split, to_data
from trained import TrainedRun, device_for, find_runs, graph_dir_of, load_graphs, pr_author_nodes, raw_graph
from feature_groups import GROUPS, NUMERIC_DIMS  # noqa: E402  (path set by trained)

BUDGET = 2000
MAX_CHANGES = 3
PERCENTILES = (10, 30, 50, 70, 90)
PER_CLASS_AND_BIN = 25
BATCH = 64

NAMES = {
    "pr": ["total churn", "number of commits", "includes tests", "test churn", "test files", "test-to-source ratio",
           "source churn", "source files", "title words", "description words", "readability (CLI)",
           "technical keywords", "marked as a bug fix"],
    "author": ["prior PRs", "prior buggy PRs", "prior clean PRs", "prior bug rate", "prior average PR size",
               "is a core contributor", "is a first-time author", "commits in this PR"],
    "commit": ["lines added", "lines deleted", "lines changed", "position in the PR", "days after the PR opened",
               "files changed", "files added", "files deleted", "files modified", "files renamed"],
    "file": ["lines added", "lines deleted", "is a test file", "is a config file", "is a source file", "is added",
             "is modified", "is removed", "is renamed", "file type code"],
}
GROUP_OF = {(nt, c): g for g, spec in GROUPS.items() for nt, cols in spec.items() for c in cols}
CHANGEABLE = ("size", "tests", "text")
CHURN_COLS = (0, 3, 6)                      # PR total, test and source churn
# Churn numbers held at their original value for the size-driven check: the PR's total, test and source
# churn, and the lines added, deleted and changed of each commit and file
CHURN = {("pr", 0), ("pr", 3), ("pr", 6), ("commit", 0), ("commit", 1), ("commit", 2), ("file", 0), ("file", 1)}
RELATIONS = [   # a link and its reverse; removing a link removes both directions
    (("file", "modified_by", "commit"), ("commit", "rev_modified_by", "file"), "file", "commit"),
    (("commit", "belongs_to", "pr"), ("pr", "rev_belongs_to", "commit"), "commit", "PR"),
    (("author", "authored", "commit"), ("commit", "rev_authored", "author"), "author", "commit"),
    (("author", "created", "pr"), ("pr", "rev_created", "author"), "author", "PR"),
    (("file", "relates_to", "file"), ("file", "relates_to", "file"), "file", "file"),
]
SPACES = ("E1", "E2", "E3")
SEARCHES = ("greedy", "random")


# ---------------------------------------------------------------------- consistency rules

def _rules(x: dict, n_files: int) -> dict:
    """Rules every real PR obeys, on raw values: name -> holds (True/False). n_files: files of its real change."""
    pr = x["pr"][0]
    au, cm, fl = (x.get(nt, np.zeros((0, NUMERIC_DIMS[nt]))) for nt in ("author", "commit", "file"))
    close = lambda a, b, tol=0.5: abs(a - b) <= tol  # noqa: E731
    out = {
        "PR churn is test churn plus source churn": close(pr[0], pr[3] + pr[6]),
        "test and source file counts match the PR's files": close(pr[4] + pr[7], min(n_files, 100)),
        "includes tests matches the test file count": bool(pr[2] >= 0.5) == bool(pr[4] > 0.5),
        "test-to-source ratio matches the churns": close(pr[5], round(pr[3] / pr[6], 3) if pr[6] > 0.5 else 0.0, 0.0011),
        "PR churn is the sum of its files' churn": close(pr[0], float(fl[:, 0].sum() + fl[:, 1].sum())) if len(fl) else True,
    }
    if len(au):
        prs, buggy, clean, rate = au[:, 0], au[:, 1], au[:, 2], au[:, 3]
        labelled = buggy + clean
        expect = np.where(labelled > 0.5, np.round(buggy / np.maximum(labelled, 1), 3), 0.0)
        out["prior bug rate is prior buggy over prior labelled PRs"] = bool(np.all(np.abs(rate - expect) <= 0.0011))
        out["prior buggy plus clean PRs at most prior PRs"] = bool(np.all(labelled <= prs + 0.5))
        out["first-time author means no prior PRs"] = bool(np.all((au[:, 6] >= 0.5) == (prs < 0.5)))
        out["core contributor means more than 10 prior PRs"] = bool(np.all((au[:, 5] >= 0.5) == (prs > 10.5)))
        out["author's commits at most the PR's commits"] = bool(np.all(au[:, 7] <= pr[1] + 0.5))
    if len(cm):
        out["commit lines changed are lines added plus deleted"] = bool(np.all(np.abs(cm[:, 2] - cm[:, 0] - cm[:, 1]) <= 0.5))
        out["commit file counts add up"] = bool(np.all(cm[:, 6] + cm[:, 7] + cm[:, 8] + cm[:, 9] <= cm[:, 5] + 0.5))
    if len(fl):
        out["a file has at most one change type"] = bool(np.all(fl[:, 5:9].sum(axis=1) <= 1.5))
        out["a file has one file kind"] = bool(np.all(np.abs(fl[:, 2:5].sum(axis=1) - 1) <= 0.5))
    return out


# ---------------------------------------------------------------------- one PR under search

class Case:
    """One flagged PR: its prepared graph, raw values, record, and the frozen run that scores it."""

    def __init__(self, n, graph, raw_x, raw_dict, rec, run, label, size_bin, values, builder):
        self.n, self.graph, self.raw, self.rec, self.run = n, graph, raw_x, rec, run
        self.label, self.size_bin, self.values, self.builder = label, size_bin, values, builder
        self.threshold = run.threshold
        self.prob = float(run.score([graph])[0])
        self.files = [f.replace("\\", "/").rsplit("/", 1)[-1] for f in raw_dict["file"]["filenames"]]
        self.pr_authors = set(pr_author_nodes(graph).tolist())
        self.paths = [f.path for f in rec.changed]
        self.rules0 = _rules(raw_x, len(self.paths))
        self.cache = {}

    # -- number and link edits (E1, E2)

    def singles(self, space, used=()):
        used = {edit_key(e) for e in used}
        out = []
        for nt, width in NUMERIC_DIMS.items():
            if nt not in self.raw:
                continue
            for c in range(width):
                if space == "E2" and GROUP_OF.get((nt, c)) not in CHANGEABLE:
                    continue
                for i in range(len(self.raw[nt])):
                    if ("num", nt, i, c) in used:
                        continue
                    now = float(self.raw[nt][i, c])
                    for v in self.values[(nt, c)]:
                        if abs(v - now) > 1e-6:
                            out.append(("num", nt, i, c, v))
        if space == "E1":
            for r, (fwd, _, _, _) in enumerate(RELATIONS):
                if fwd not in self.graph.edge_types:
                    continue
                pairs = {tuple(p) for p in self.graph[fwd].edge_index.t().tolist()}
                if fwd[0] == fwd[2]:
                    pairs = {(min(a, b), max(a, b)) for a, b in pairs}
                for i, j in sorted(pairs):
                    if ("edge", r, i, j) not in used:
                        out.append(("edge", r, i, j))
        return out

    def apply(self, edits, base=None):
        g = (base if base is not None else self.graph).clone()
        for e in edits:
            if e[0] == "num":
                _, nt, i, c, v = e
                s = self.run.stats[nt]
                g[nt].x[i, c] = (v - s["mean"][c]) / s["std"][c]
            else:
                _, r, i, j = e
                fwd, rev = RELATIONS[r][0], RELATIONS[r][1]
                for et, a, b in ((fwd, i, j), (rev, j, i)) + (((fwd, j, i),) if fwd[0] == fwd[2] else ()):
                    ei = g[et].edge_index
                    g[et].edge_index = ei[:, ~((ei[0] == a) & (ei[1] == b))]
        return g

    def raw_after(self, edits):
        x = {nt: a.copy() for nt, a in self.raw.items()}
        for e in edits:
            if e[0] == "num":
                x[e[1]][e[2], e[3]] = e[4]
        return x

    # -- moved files (E3)

    def e3_scores(self, sets):
        """Scores of the PR without each set of files (cached), rebuilt and normalised like every graph."""
        todo = [s for s in dict.fromkeys(frozenset(s) for s in sets) if s not in self.cache]
        for i in range(0, len(todo), BATCH):
            chunk, datas = [], []
            for s in todo[i:i + BATCH]:
                try:
                    d = to_data(self.builder.build(split(self.rec, sorted(s))[0]))
                except ValueError:                 # a file that cannot be moved: never a counterfactual
                    d = None
                if d is None:
                    self.cache[s] = float("inf")
                else:
                    chunk.append(s)
                    datas.append(d)
            if datas:
                self.run.prepare(datas)
                for s, p in zip(chunk, self.run.score(datas)):
                    self.cache[s] = float(p)
        return [self.cache[frozenset(s)] for s in sets]

    def e3_graph(self, moved, part=0):
        d = to_data(self.builder.build(split(self.rec, sorted(moved))[part]))
        self.run.prepare([d])
        return d


def edit_key(e):
    return e[:4] if e[0] in ("num", "edge") else e[:2]


class Budget:
    def __init__(self, calls, seconds):
        self.left, self.used, self.deadline = calls, 0, time.time() + seconds

    def take(self, n):
        n = max(0, min(n, self.left))
        self.left -= n
        self.used += n
        return n

    def out(self):
        return self.left <= 0 or time.time() > self.deadline

    def reason(self):
        return "budget" if self.left <= 0 else "time"


# ---------------------------------------------------------------------- searches

def greedy(case, space, rng, budget):
    state, score, cut, stop = [], case.prob, 0, "three changes"
    for _ in range(MAX_CHANGES if space != "E3" else min(MAX_CHANGES, len(case.paths) - 1)):
        if space == "E3":
            cands = [p for p in case.paths if p not in state]
        else:
            cands = case.singles(space, state)
            rng.shuffle(cands)
        base = case.apply(state) if space != "E3" else None
        best, i = None, 0
        while i < len(cands) and not budget.out():
            batch = cands[i:i + budget.take(min(BATCH, len(cands) - i))]
            if space == "E3":
                scores = case.e3_scores([state + [p] for p in batch])
            else:
                scores = case.run.score([case.apply([c], base) for c in batch])
            j = int(np.argmin(scores))
            if best is None or scores[j] < best[1]:
                best = (batch[j], float(scores[j]))
            i += len(batch)
        cut += i < len(cands)
        if best is None:
            stop = budget.reason()
            break
        if best[1] >= score:
            stop = "no change lowers the score"
            break
        state.append(best[0])
        score = best[1]
        if score < case.threshold:
            return state, score, "flipped", cut
        if budget.out():
            stop = budget.reason()
            break
    return None, score, stop, cut


def random_search(case, space, rng, budget):
    best = None                                                  # (changes, score, edits)
    if space == "E3":
        n, top = len(case.paths), min(MAX_CHANGES, len(case.paths) - 1)
        total = sum(comb(n, k) for k in range(1, top + 1))
        if total <= budget.left:
            pool = [list(c) for k in range(1, top + 1) for c in itertools.combinations(case.paths, k)]
            rng.shuffle(pool)
        else:
            pool, seen = [], set()
            while len(pool) < budget.left:
                k = int(rng.integers(1, top + 1))
                s = frozenset(rng.choice(n, size=k, replace=False).tolist())
                if s not in seen:
                    seen.add(s)
                    pool.append([case.paths[i] for i in sorted(s)])
        i = 0
        while i < len(pool) and not budget.out():
            batch = pool[i:i + budget.take(min(BATCH, len(pool) - i))]
            for moved, sc in zip(batch, case.e3_scores(batch)):
                if sc < case.threshold and (best is None or (len(moved), sc) < best[:2]):
                    best = (len(moved), sc, moved)
            i += len(batch)
            if best and best[0] == 1:
                break
        stop = "flipped" if best else ("all sets tried" if i >= len(pool) and total <= BUDGET else budget.reason())
        return (best[2], best[1], stop) if best else (None, None, stop)
    singles = case.singles(space)
    keys = [edit_key(e) for e in singles]
    while not budget.out() and singles:
        sets = []
        for _ in range(budget.take(BATCH)):
            k = int(rng.integers(1, MAX_CHANGES + 1))
            picked, used = [], set()
            for idx in rng.choice(len(singles), size=min(len(singles), k + 8), replace=False):
                if keys[idx] not in used:
                    picked.append(singles[idx])
                    used.add(keys[idx])
                    if len(picked) == k:
                        break
            sets.append(picked)
        for edits, sc in zip(sets, case.run.score([case.apply(s) for s in sets])):
            if sc < case.threshold and (best is None or (len(edits), float(sc)) < best[:2]):
                best = (len(edits), float(sc), edits)
        if best and best[0] == 1:
            break
    return (best[2], best[1], "flipped") if best else (None, None, budget.reason())


# ---------------------------------------------------------------------- describing a counterfactual

def describe(case, space, edits):
    if space == "E3":
        return "move into a PR of its own: " + ", ".join(p.rsplit("/", 1)[-1] for p in edits)
    parts = []
    for e in edits:
        if e[0] == "num":
            _, nt, i, c, v = e
            if nt == "pr":
                who = "the PR"
            elif nt == "author":
                who = "the PR's author" if i in case.pr_authors else f"commit author {i + 1}"
            elif nt == "commit":
                who = f"commit {i + 1} of {len(case.raw['commit'])}"
            else:
                who = f"file {case.files[i]}"
            parts.append(f"{NAMES[nt][c]} of {who}: {case.raw[nt][i, c]:g} to {v:g}")
        else:
            _, r, i, j = e
            _, _, a, b = RELATIONS[r]
            name = lambda kind, k: f"file {case.files[k]}" if kind == "file" else (  # noqa: E731
                "the PR" if kind == "PR" else f"{kind} {k + 1}")
            parts.append(f"remove the link between {name(a, i)} and {name(b, j)}")
    return "; ".join(parts)


def changed_groups(space, edits):
    if space == "E3":
        return ["files moved"]
    return sorted({("links" if e[0] == "edge" else GROUP_OF.get((e[1], e[3]), "other")) for e in edits})


def judge(case, space, edits, score):
    """Consistency, realisability, size-driven, and for E3 the score of the moved part."""
    out = {"groups": ";".join(changed_groups(space, edits))}
    if space == "E3":
        remaining = case.e3_graph(edits, 0)
        moved = case.e3_graph(edits, 1)
        # back to raw values; rounding removes the float error of normalising and back
        raw_rem = {nt: np.round(remaining[nt].x[:, :w].double().numpy() * np.array(case.run.stats[nt]["std"]) +
                                np.array(case.run.stats[nt]["mean"]), 3)
                   for nt, w in NUMERIC_DIMS.items() if nt in remaining.node_types}
        broken = [k for k, held in _rules(raw_rem, len(case.paths) - len(edits)).items() if case.rules0.get(k) and not held]
        held = remaining.clone()
        s = case.run.stats["pr"]
        for c in CHURN_COLS:
            held["pr"].x[0, c] = (case.raw["pr"][0, c] - s["mean"][c]) / s["std"][c]
        moved_score = float(case.run.score([moved])[0])
        out.update(broken=";".join(broken), realisable=int(not broken),
                   size_driven=int(float(case.run.score([held])[0]) >= case.threshold),
                   moved_score=round(moved_score, 6), moved_flagged=int(moved_score >= case.threshold))
        return out
    broken = [k for k, held in _rules(case.raw_after(edits), len(case.paths)).items() if case.rules0.get(k) and not held]
    only_changeable = all(e[0] == "num" and GROUP_OF.get((e[1], e[3])) in CHANGEABLE for e in edits)
    restored = [e for e in edits if not (e[0] == "num" and (e[1], e[3]) in CHURN)]
    out.update(broken=";".join(broken), realisable=int(not broken and only_changeable),
               size_driven=int(len(restored) < len(edits) and
                               float(case.run.score([case.apply(restored)])[0]) >= case.threshold))
    return out


# ---------------------------------------------------------------------- main

def training_values(graphs):
    """For every input number: the values to try (five training percentiles, or both values of a yes-or-no)."""
    values = {}
    for nt, width in NUMERIC_DIMS.items():
        x = torch.cat([g[nt].x[:, :width] for g in graphs if nt in g.node_types and g[nt].x.numel()], 0).double().numpy()
        for c in range(width):
            col = x[:, c]
            if set(np.unique(col).tolist()) <= {0.0, 1.0}:
                values[(nt, c)] = [0.0, 1.0]
            else:
                values[(nt, c)] = sorted(set(round(float(v), 3) for v in np.percentile(col, PERCENTILES)))
    return values


def choose_prs(table, run, eligible, limit, rng):
    """
    100 buggy and 100 clean flagged test PRs, 25 of each per size quartile of the test split. Small PRs are
    rarely flagged, so where a quartile has fewer than 25, the rest come evenly from the other quartiles.
    """
    test = sorted(n for n, r in table.items() if r["split"] == "test")
    quart = dict(zip(test, size_quartiles(np.array([table[n]["total_churn"] for n in test], dtype=float))))
    probs = dict(zip(run.predictions["test"]["pr"].tolist(), run.predictions["test"]["prob"].tolist()))
    chosen, counts = [], {}
    for label in (1, 0):
        flagged, pools = {}, {}
        for q in (1, 2, 3, 4):
            flagged[q] = [n for n in test if table[n]["label"] == label and quart[n] == q
                          and probs.get(n, 0) >= run.threshold]
            pools[q] = [int(n) for n in rng.permutation([n for n in flagged[q] if n in eligible])]
        take = {q: min(PER_CLASS_AND_BIN, len(pools[q])) for q in pools}
        short = 4 * PER_CLASS_AND_BIN - sum(take.values())
        while short > 0 and any(len(pools[q]) > take[q] for q in pools):
            for q in (1, 2, 3, 4):
                if short > 0 and len(pools[q]) > take[q]:
                    take[q] += 1
                    short -= 1
        for q in (1, 2, 3, 4):
            counts[(label, q)] = (len(flagged[q]), len(pools[q]), take[q])
            chosen += sorted(pools[q][:take[q]])
    rng.shuffle(chosen)
    return [int(n) for n in chosen[:limit]] if limit else [int(n) for n in chosen], counts, quart


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="A", choices=["A"], help="model A (model B's graphs need CodeBERT)")
    parser.add_argument("--setting", default="full")
    parser.add_argument("--seed", type=int, default=42, help="the trained run to explain")
    parser.add_argument("--limit", type=int, default=None, help="search only the first N PRs of the sample (dry run)")
    parser.add_argument("--spaces", default=",".join(SPACES))
    parser.add_argument("--max-seconds", type=float, default=600, help="per PR, space and search")
    parser.add_argument("--graph-dir", type=Path, default=None)
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn")
    parser.add_argument("--out", type=Path, default=OUTPUTS / "s6")
    parser.add_argument("--no-cuda", action="store_true")
    args = parser.parse_args()
    started = time.time()
    spaces = [s for s in args.spaces.split(",") if s in SPACES]

    table = load_pr_table()
    eligible = {int(r["pr_number"]) for r in read_csv(DATA / "kafka_reproduce.csv") if r["eligible"] == "1"}
    run_dir = find_runs(args.gnn_dir, args.config, args.setting, [args.seed])[0]
    run = TrainedRun(run_dir, device_for(args.no_cuda))
    graph_dir = graph_dir_of(run_dir, args.graph_dir)
    rng = np.random.default_rng(0)
    prs, counts, quart = choose_prs(table, run, eligible, args.limit, rng)
    print(f"{len(prs)} PRs to search; seed {args.seed}, threshold {run.threshold:.3f}", flush=True)

    train = {n for n, r in table.items() if r["split"] == "train"}
    graphs = load_graphs(graph_dir, train | set(prs))
    values = training_values([graphs[n] for n in train if n in graphs])
    raw_x = {n: {nt: graphs[n][nt].x[:, :w].double().numpy().copy() for nt, w in NUMERIC_DIMS.items()
                 if nt in graphs[n].node_types} for n in prs if n in graphs}
    for n in list(graphs):
        if n not in prs:
            del graphs[n]
    run.prepare([graphs[n] for n in prs if n in graphs])
    db, clone = mongo_db(), Clone()
    builder = GraphBuilder(db)
    records = {n: rec for n, rec, _ in load_records(db, clone, prs) if rec is not None}

    rows, edit_rows = [], []
    for k, n in enumerate(prs, 1):
        if n not in records or n not in graphs:
            continue
        case = Case(n, graphs[n], raw_x[n], raw_graph(graph_dir, n), records[n], run,
                    table[n]["label"], quart[n], values, builder)
        for space in spaces:
            for search in SEARCHES:
                srng = np.random.default_rng([args.seed, n, SPACES.index(space), SEARCHES.index(search)])
                budget = Budget(BUDGET, args.max_seconds)
                t0 = time.time()
                if search == "greedy":
                    edits, score, stop, cut = greedy(case, space, srng, budget)
                else:
                    (edits, score, stop), cut = random_search(case, space, srng, budget), 0
                row = {"pr_number": n, "label": "buggy" if case.label == 1 else "clean", "size_quartile": int(case.size_bin),
                       "real_files": len(case.paths), "graph_files": len(case.files), "prob": round(case.prob, 6),
                       "space": space, "search": search, "found": int(edits is not None),
                       "changes": len(edits) if edits else "", "score_after": round(score, 6) if score is not None else "",
                       "calls": budget.used, "seconds": round(time.time() - t0, 2), "stop": stop, "steps_cut": cut}
                if edits:
                    row.update(judge(case, space, edits, score))
                    edit_rows.append({"pr_number": n, "space": space, "search": search, "label": row["label"],
                                      "changes": len(edits), "counterfactual": describe(case, space, edits),
                                      "groups": row["groups"], "broken_rules": row["broken"],
                                      "realisable": row["realisable"], "size_driven": row["size_driven"]})
                rows.append(row)
        print(f"  {k}/{len(prs)} PRs, {time.time() - started:.0f}s", flush=True)

    out_dir = args.out / f"{args.config}_{args.setting}_seed{args.seed}"
    fields = ["pr_number", "label", "size_quartile", "real_files", "graph_files", "prob", "space", "search", "found",
              "changes", "score_after", "calls", "seconds", "stop", "steps_cut", "groups", "broken", "realisable",
              "size_driven", "moved_score", "moved_flagged"]
    write_csv(out_dir / "results.csv", rows, fields)
    write_csv(out_dir / "edits.csv", edit_rows, ["pr_number", "space", "search", "label", "changes", "counterfactual",
                                                 "groups", "broken_rules", "realisable", "size_driven"])
    summary = summarise(rows, counts, args, run, time.time() - started)
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    print(summary)
    print(f"Wrote {out_dir}")


def summarise(rows, counts, args, run, seconds) -> str:
    prs = sorted({r["pr_number"] for r in rows})
    lines = [f"# RQ2 counterfactual searches: model {args.config}, setting {args.setting}, seed {args.seed}", "",
             f"Generated by `study/s6_rq2_search.py` in {seconds / 60:.1f} minutes. {len(prs)} flagged test PRs, "
             f"threshold {run.threshold:.3f}, budget {BUDGET} model calls per PR, space and search, at most "
             f"{MAX_CHANGES} changes. 95% intervals resample PRs.", "",
             "## Which PRs", "", "| Flag | Size quartile | Flagged | S4 eligible | Chosen |", "|---|---|---|---|---|"]
    for (label, q), (pool, ok, pick) in counts.items():
        lines.append(f"| {'correct (buggy)' if label else 'wrong (clean)'} | Q{q} | {pool} | {ok} | {pick} |")

    def rate(part, key, value=1):
        v = np.array([1.0 if r.get(key) == value or r.get(key) == str(value) else 0.0 for r in part])
        if not len(v):
            return "n/a"
        lo, hi = bootstrap(lambda idx: float(v[idx].mean()), len(v))
        return f"{fmt(v.mean())} [{fmt(lo)}, {fmt(hi)}]"

    lines += ["", "## Did the search find a counterfactual?", "",
              "| Space | Search | PRs | Found | 1 change | 2 changes | 3 changes | Median calls | Median seconds | "
              "Stopped by time | Greedy step cut by the budget |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for space in SPACES:
        for search in SEARCHES:
            part = [r for r in rows if r["space"] == space and r["search"] == search]
            if not part:
                continue
            found = [r for r in part if r["found"]]
            share = lambda k: fmt(sum(1 for r in found if r["changes"] == k) / len(part))  # noqa: E731
            lines.append(f"| {space} | {search} | {len(part)} | {rate(part, 'found')} | {share(1)} | {share(2)} | {share(3)} | "
                         f"{np.median([r['calls'] for r in part]):.0f} | {np.median([r['seconds'] for r in part]):.1f} | "
                         f"{sum(1 for r in part if r['stop'] == 'time')} | "
                         f"{fmt(np.mean([r['steps_cut'] > 0 for r in part])) if search == 'greedy' else ''} |")

    lines += ["", "## What the counterfactuals change", "",
              "Share of the counterfactuals found that touch each group (a counterfactual can touch several)."]
    groups = sorted({g for r in rows if r.get("groups") for g in r["groups"].split(";")})
    lines += ["", "| Space | Search | Found | " + " | ".join(groups) + " |", "|---|---|---|" + "---|" * len(groups)]
    for space in SPACES:
        for search in SEARCHES:
            found = [r for r in rows if r["space"] == space and r["search"] == search and r["found"]]
            if found:
                cells = [fmt(sum(1 for r in found if g in r["groups"].split(";")) / len(found)) for g in groups]
                lines.append(f"| {space} | {search} | {len(found)} | " + " | ".join(cells) + " |")

    lines += ["", "## Consistent, realisable, size-driven", "",
              "Shares of the counterfactuals found. Broken: breaks a rule the original PR obeyed. Realisable: breaks "
              "no rule and changes only size, tests or text (E3: by construction). Size-driven: the flip disappears "
              "when the PR's churn is held at its original value.", "",
              "| Space | Search | Found | Breaks a rule | Realisable | Realisable, of all PRs | Size-driven | "
              "Moved part flagged (E3) |", "|---|---|---|---|---|---|---|---|"]
    for space in SPACES:
        for search in SEARCHES:
            part = [r for r in rows if r["space"] == space and r["search"] == search]
            found = [r for r in part if r["found"]]
            if not found:
                continue
            moved = fmt(np.mean([r["moved_flagged"] for r in found])) if space == "E3" else ""
            lines.append(f"| {space} | {search} | {len(found)} | {fmt(np.mean([bool(r['broken']) for r in found]))} | "
                         f"{fmt(np.mean([r['realisable'] for r in found]))} | "
                         f"{fmt(sum(r['realisable'] for r in found) / len(part))} | "
                         f"{fmt(np.mean([r['size_driven'] for r in found]))} | {moved} |")
    broken = Counter(b for r in rows if r.get("broken") for b in r["broken"].split(";"))
    if broken:
        lines += ["", "Rules broken most often: " + ", ".join(f"{k} ({v})" for k, v in broken.most_common(6)) + "."]

    lines += ["", "## Correct and wrong flags", "", "| Space | Search | Found, buggy PRs | Found, clean PRs |",
              "|---|---|---|---|"]
    for space in SPACES:
        for search in SEARCHES:
            part = [r for r in rows if r["space"] == space and r["search"] == search]
            if part:
                lines.append(f"| {space} | {search} | {rate([r for r in part if r['label'] == 'buggy'], 'found')} | "
                             f"{rate([r for r in part if r['label'] == 'clean'], 'found')} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
