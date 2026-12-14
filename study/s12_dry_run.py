"""Run S12's non-reportable 20-PR end-to-end plumbing check."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pickle
import sys
from collections import Counter
from pathlib import Path

import numpy as np

from common import OUTPUTS, SEEDS
from s12_controls import random_controls
from s12_replay import (DEFAULT_CLONE, DEFAULT_GRAPH_DIR, CandidateGraphBuilder, PRClone, ReplayError,
                        apply_fix_patch, load_damage_lines, replay_groups)
from trained import TrainedRun, device_for

from code_graph_data import code_graph_to_hetero_data

DEFAULT_RUNS = OUTPUTS / "gnn" / "S9" / "C"
DEFAULT_OUT = OUTPUTS / "s12" / "dry_run_check.json"
RELOAD_TOLERANCE = 1e-5


def stable_pr_order(prs) -> list[int]:
    def key(pr: int):
        digest = hashlib.sha256(f"s12-dry-run\0{int(pr)}".encode()).digest()
        return digest, int(pr)
    return sorted({int(pr) for pr in prs}, key=key)


def _score(raw: dict, runs: list[TrainedRun]) -> list[float]:
    values = []
    for run in runs:
        graph = code_graph_to_hetero_data(raw, bookkeeping=True)
        if graph is None:
            raise ReplayError("candidate_has_no_files")
        run.prepare([graph])
        value = float(run.score([graph], batch_size=1)[0])
        if not math.isfinite(value):
            raise ReplayError("non_finite_score", str(run.seed))
        values.append(value)
    return values


def _saved_probability(run: TrainedRun, pr_number: int) -> float:
    prediction = run.predictions.get("test")
    where = [] if prediction is None else np.where(prediction["pr"] == int(pr_number))[0]
    if len(where) != 1:
        raise ReplayError("missing_saved_test_probability", f"seed {run.seed}, PR {pr_number}")
    return float(prediction["prob"][where[0]])


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prs", type=int, default=20)
    parser.add_argument("--clone", type=Path, default=DEFAULT_CLONE)
    parser.add_argument("--graph-dir", type=Path, default=DEFAULT_GRAPH_DIR)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUNS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--no-cuda", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    if args.prs < 1:
        raise SystemExit("--prs must be positive")
    groups = replay_groups(load_damage_lines())
    by_pr = {}
    for key, rows in groups.items():
        by_pr.setdefault(key.pr_number, []).append((key, rows))
    for rows in by_pr.values():
        rows.sort(key=lambda item: item[0].fix)

    device = device_for(args.no_cuda)
    runs = [TrainedRun(args.run_dir / f"seed{seed}", device) for seed in SEEDS]
    clone = PRClone(args.clone)
    exclusions = Counter()
    completed = []
    max_reload = 0.0
    candidates_scored = 0
    try:
        for pr_number in stable_pr_order(by_pr):
            graph_file = args.graph_dir / f"PR_{pr_number}.pkl"
            if not graph_file.is_file():
                exclusions["missing_graph"] += 1
                continue
            try:
                with open(graph_file, "rb") as handle:
                    raw = pickle.load(handle)
                builder = CandidateGraphBuilder(raw, clone)
            except ReplayError as exc:
                exclusions[exc.reason] += 1
                continue
            head_files = {path: value for path, value in builder.head_files.items() if value is not None}

            selected = None
            for key, rows in by_pr[pr_number]:
                try:
                    fixed = apply_fix_patch(args.clone, key, rows, head_files)
                    profile, controls = random_controls(key, head_files, fixed.files)
                    real = builder.build(fixed.files)
                    held = builder.build(fixed.files, held_size=True)
                    # Build every control before observing a score. A later control failure therefore
                    # cannot select a replay because its earlier controls happened to score well.
                    random_graphs = [builder.build(control.files) for control in controls]
                    held_random_graphs = [builder.build(control.files, held_size=True) for control in controls]
                except ReplayError as exc:
                    exclusions[exc.reason] += 1
                    continue
                selected = (key, fixed, profile, controls, real, held, random_graphs, held_random_graphs)
                break
            if selected is None:
                exclusions["pr_without_eligible_replay"] += 1
                continue

            key, fixed, profile, controls, real, held, random_graphs, held_random_graphs = selected
            original_scores = _score(raw, runs)
            reload_errors = [abs(value - _saved_probability(run, pr_number))
                             for value, run in zip(original_scores, runs)]
            if max(reload_errors) > RELOAD_TOLERANCE:
                raise ReplayError("saved_probability_reproduction_failed",
                                  f"PR {pr_number}: {max(reload_errors):.3g}")
            max_reload = max(max_reload, *reload_errors)
            _score(real, runs)
            _score(held, runs)
            for candidate in random_graphs:
                _score(candidate, runs)
            for candidate in held_random_graphs:
                _score(candidate, runs)
            candidates_scored += 13 * len(runs)

            completed.append({
                "pr_number": pr_number,
                "fix": key.fix,
                "paths": list(fixed.paths),
                "edit_units": int(sum(profile.values())),
                "scopes": len(profile),
                "controls": len(controls),
                "control_attempts": [control.attempt for control in controls],
            })
            print(f"[{len(completed)}/{args.prs}] PR {pr_number}: {sum(profile.values())} units, "
                  f"{len(profile)} scopes, 5 controls, 65 scores", flush=True)
            if len(completed) == args.prs:
                break
    finally:
        clone.close()

    record = {
        "status": "passed" if len(completed) == args.prs else "incomplete",
        "purpose": "non-reportable S12 plumbing check; candidate probabilities discarded",
        "requested_prs": args.prs,
        "completed_prs": len(completed),
        "starting_prs": len(by_pr),
        "starting_replays": len(groups),
        "model": "S9/C",
        "seeds": list(SEEDS),
        "device": str(device),
        "reload_tolerance": RELOAD_TOLERANCE,
        "reload_max_abs_diff": max_reload,
        "candidate_scores_checked_then_discarded": candidates_scored,
        "exclusions_before_selection": dict(sorted(exclusions.items())),
        "checks": completed,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"{record['status']}: {len(completed)}/{args.prs} PRs; check {args.output}")
    if record["status"] != "passed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
