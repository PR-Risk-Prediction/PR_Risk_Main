"""S12 RQ5 real-fix replay, matched random controls and the fixed go/no-go test."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import pickle
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable

import numpy as np
from scipy.stats import wilcoxon

from common import OUTPUTS, REPO, SEEDS, a12, bootstrap, holm, load_pr_table
from s12_controls import random_controls
from s12_dry_run import RELOAD_TOLERANCE, _saved_probability, _score
from s12_replay import (DEFAULT_CLONE, DEFAULT_GRAPH_DIR, CandidateGraphBuilder, PRClone, ReplayError,
                        apply_fix_patch, load_damage_lines, replay_groups)
from trained import TrainedRun, device_for

DEFAULT_RUNS = OUTPUTS / "gnn" / "S9" / "C"
DEFAULT_OUT = OUTPUTS / "s12"
REPS = 1000
COHORT_FIELDS = (
    "pr_number", "fix", "issues", "evidence_rows", "paths", "status", "reason", "detail",
    "edit_units", "scopes", "control_attempts", "patch_sha256", "elapsed_seconds",
)
REPLAY_FIELDS = (
    "pr_number", "fix", "seed", "threshold", "original_prob", "real_prob", "held_real_prob",
    "random_0_prob", "random_1_prob", "random_2_prob", "random_3_prob", "random_4_prob",
    "held_random_0_prob", "held_random_1_prob", "held_random_2_prob", "held_random_3_prob",
    "held_random_4_prob", "random_mean_prob", "held_random_mean_prob", "real_drop", "random_drop",
    "held_real_drop", "held_random_drop", "original_flagged", "real_flagged",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def protocol_digest(run_dir: Path) -> str:
    files = [
        Path(__file__),
        Path(__file__).with_name("s12_replay.py"),
        Path(__file__).with_name("s12_controls.py"),
        REPO / "docs" / "studies" / "S12_RQ5_PLAN.md",
        Path(__file__).with_name("data") / "kafka_damaged_lines.csv.gz",
    ]
    for seed in SEEDS:
        folder = run_dir / f"seed{seed}"
        files.extend(folder / name for name in (
            "run.json", "predictions.csv", "normalisation.json", "token_vocabulary.json", "best_model.pt"
        ))
    digest = hashlib.sha256()
    for path in files:
        if not path.is_file():
            raise FileNotFoundError(path)
        digest.update(path.relative_to(REPO).as_posix().encode() + b"\0")
        with open(path, "rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def _cohort_row(key, rows) -> dict:
    return {
        "pr_number": key.pr_number,
        "fix": key.fix,
        "issues": " ".join(sorted({row.issue for row in rows})),
        "evidence_rows": len(rows),
        "paths": " ".join(sorted({row.path for row in rows})),
        "status": "excluded",
        "reason": "",
        "detail": "",
        "edit_units": "",
        "scopes": "",
        "control_attempts": "",
        "patch_sha256": "",
        "elapsed_seconds": "",
    }


def _exclude(row: dict, exc: ReplayError, elapsed: float = 0.0) -> dict:
    row.update(reason=exc.reason, detail=exc.detail, elapsed_seconds=round(elapsed, 3))
    return row


def _float(value: float) -> float:
    return round(float(value), 9)


def process_pr(pr_number: int, items, graph_file: Path, clone: PRClone,
               runs: list[TrainedRun]) -> dict:
    started = time.monotonic()
    cohort = [_cohort_row(key, rows) for key, rows in items]
    if not graph_file.is_file():
        exc = ReplayError("missing_graph", str(graph_file))
        return {"cohort": [_exclude(row, exc) for row in cohort], "replays": []}
    try:
        with open(graph_file, "rb") as handle:
            raw = pickle.load(handle)
        builder = CandidateGraphBuilder(raw, clone)
        original = _score(raw, runs)
        errors = [abs(value - _saved_probability(run, pr_number)) for value, run in zip(original, runs)]
        if max(errors) > RELOAD_TOLERANCE:
            raise ReplayError("saved_probability_reproduction_failed", f"{max(errors):.3g}")
    except ReplayError as exc:
        return {"cohort": [_exclude(row, exc, time.monotonic() - started) for row in cohort], "replays": []}

    head_files = {path: value for path, value in builder.head_files.items() if value is not None}
    replay_rows = []
    for cohort_row, (key, evidence) in zip(cohort, items):
        replay_started = time.monotonic()
        try:
            fixed = apply_fix_patch(clone.path, key, evidence, head_files)
            profile, controls = random_controls(key, head_files, fixed.files)
            real = _score(builder.build(fixed.files), runs)
            held_real = _score(builder.build(fixed.files, held_size=True), runs)
            random = [_score(builder.build(control.files), runs) for control in controls]
            held_random = [_score(builder.build(control.files, held_size=True), runs) for control in controls]
        except ReplayError as exc:
            _exclude(cohort_row, exc, time.monotonic() - replay_started)
            continue

        cohort_row.update(
            status="eligible",
            edit_units=sum(profile.values()),
            scopes=len(profile),
            control_attempts=" ".join(str(control.attempt) for control in controls),
            patch_sha256=fixed.patch_sha256,
            elapsed_seconds=round(time.monotonic() - replay_started, 3),
        )
        for seed_index, (seed, run) in enumerate(zip(SEEDS, runs)):
            random_values = [values[seed_index] for values in random]
            held_values = [values[seed_index] for values in held_random]
            random_mean = float(np.mean(random_values))
            held_mean = float(np.mean(held_values))
            replay_rows.append({
                "pr_number": pr_number,
                "fix": key.fix,
                "seed": seed,
                "threshold": _float(run.threshold),
                "original_prob": _float(original[seed_index]),
                "real_prob": _float(real[seed_index]),
                "held_real_prob": _float(held_real[seed_index]),
                **{f"random_{i}_prob": _float(value) for i, value in enumerate(random_values)},
                **{f"held_random_{i}_prob": _float(value) for i, value in enumerate(held_values)},
                "random_mean_prob": _float(random_mean),
                "held_random_mean_prob": _float(held_mean),
                "real_drop": _float(original[seed_index] - real[seed_index]),
                "random_drop": _float(original[seed_index] - random_mean),
                "held_real_drop": _float(original[seed_index] - held_real[seed_index]),
                "held_random_drop": _float(original[seed_index] - held_mean),
                "original_flagged": int(original[seed_index] >= run.threshold),
                "real_flagged": int(real[seed_index] >= run.threshold),
            })
    return {"cohort": cohort, "replays": replay_rows, "reload_max_abs_diff": max(errors),
            "elapsed_seconds": time.monotonic() - started}


def _write_csv(path: Path, rows: Iterable[dict], fields) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(rows)


def aggregate_prs(replay_rows: list[dict]) -> list[dict]:
    by_replay = defaultdict(list)
    for row in replay_rows:
        by_replay[(int(row["pr_number"]), row["fix"])].append(row)
    replay_values = []
    for (pr_number, fix), rows in sorted(by_replay.items()):
        if {int(row["seed"]) for row in rows} != set(SEEDS):
            raise ValueError(f"PR {pr_number} fix {fix}: incomplete seeds")
        replay_values.append({
            "pr_number": pr_number,
            "fix": fix,
            **{name: float(np.mean([float(row[name]) for row in rows]))
               for name in ("real_drop", "random_drop", "held_real_drop", "held_random_drop")},
        })
    by_pr = defaultdict(list)
    for row in replay_values:
        by_pr[row["pr_number"]].append(row)
    return [{
        "pr_number": pr_number,
        "n_replays": len(rows),
        **{name: float(np.mean([row[name] for row in rows]))
           for name in ("real_drop", "random_drop", "held_real_drop", "held_random_drop")},
    } for pr_number, rows in sorted(by_pr.items())]


def _comparison(pr_rows: list[dict], real_name: str, random_name: str, reps: int = REPS) -> dict:
    real = np.array([row[real_name] for row in pr_rows], dtype=float)
    random = np.array([row[random_name] for row in pr_rows], dtype=float)
    p = float(wilcoxon(real, random, alternative="two-sided").pvalue) if np.any(real != random) else 1.0
    intervals = {}
    for name, values in (("real", real), ("random", random), ("difference", real - random)):
        intervals[name] = bootstrap(lambda idx, values=values: float(np.mean(values[idx])), len(values), reps=reps)
    return {
        "n_prs": len(pr_rows),
        "mean_real_drop": float(real.mean()),
        "mean_random_drop": float(random.mean()),
        "mean_difference": float((real - random).mean()),
        "wilcoxon_p": p,
        "a12": a12(real, random),
        "bootstrap_95": intervals,
    }


def _profiles(pr_rows: list[dict], table: dict) -> list[dict]:
    train = [row for row in table.values() if row["split"] == "train"]
    q = lambda field, p: float(np.percentile([row[field] for row in train], p))
    labelled_rates = [row["author_prior_bug_rate"] for row in train if row["author_prior_labelled"] > 0]
    rate_cut = float(np.median(labelled_rates))
    commits_cut, words_cut = q("num_commits", 75), q("description_words", 25)
    definitions = [
        ("first_time", "first-time", "experienced", lambda row: row["first_time"] == 1,
         lambda row: row["first_time"] == 0, None),
        ("prior_bug_rate", "high", "low",
         lambda row: row["author_prior_labelled"] > 0 and row["author_prior_bug_rate"] >= rate_cut,
         lambda row: row["author_prior_labelled"] > 0 and row["author_prior_bug_rate"] < rate_cut, rate_cut),
        ("core", "not core", "core", lambda row: row["core_contributor"] == 0,
         lambda row: row["core_contributor"] == 1, None),
        ("commits", "many", "fewer", lambda row: row["num_commits"] >= commits_cut,
         lambda row: row["num_commits"] < commits_cut, commits_cut),
        ("description", "short", "longer", lambda row: row["description_words"] <= words_cut,
         lambda row: row["description_words"] > words_cut, words_cut),
        ("bug_fix", "bug fix", "not a bug fix", lambda row: row["bug_fix"] == 1,
         lambda row: row["bug_fix"] == 0, None),
    ]
    out = []
    for name, group_label, other_label, in_group, in_other, cut in definitions:
        entry = {"profile": name, "group_label": group_label, "other_label": other_label, "cut": cut}
        for side, predicate in (("group", in_group), ("other", in_other)):
            part = [row for row in pr_rows if predicate(table[row["pr_number"]])]
            entry[side] = {
                "n": len(part),
                "mean_real_drop": float(np.mean([row["real_drop"] for row in part])) if part else None,
                "mean_random_drop": float(np.mean([row["random_drop"] for row in part])) if part else None,
                "mean_difference": float(np.mean([row["real_drop"] - row["random_drop"] for row in part]))
                                   if part else None,
            }
        out.append(entry)
    return out


def summarise(cohort: list[dict], replay_rows: list[dict], table: dict, reps: int = REPS) -> dict:
    eligible = [row for row in cohort if row["status"] == "eligible"]
    prs = aggregate_prs(replay_rows)
    main = _comparison(prs, "real_drop", "random_drop", reps)
    main["wilcoxon_p_holm"] = holm({"real_vs_random": main["wilcoxon_p"]})["real_vs_random"]
    main["direction_holds"] = main["mean_real_drop"] > main["mean_random_drop"]
    main["go"] = bool(main["direction_holds"] and main["wilcoxon_p_holm"] < 0.05 and main["a12"] >= 0.56)
    held = _comparison(prs, "held_real_drop", "held_random_drop", reps)
    reasons = Counter(row["reason"] for row in cohort if row["status"] != "eligible")
    return {
        "decision": "go" if main["go"] else "no-go",
        "wording": "repair directions permitted" if main["go"] else "localisation only; no what-to-change wording",
        "cohort": {
            "starting_replays": len(cohort),
            "starting_prs": len({int(row["pr_number"]) for row in cohort}),
            "eligible_replays": len(eligible),
            "eligible_prs": len(prs),
            "exclusions": dict(sorted(reasons.items())),
        },
        "main": main,
        "held_size_sensitivity": held,
        "process_profiles": _profiles(prs, table),
        "pr_values": prs,
        "bootstrap_reps": reps,
    }


def markdown(summary: dict) -> str:
    cohort, main, held = summary["cohort"], summary["main"], summary["held_size_sensitivity"]
    f = lambda value: f"{value:.3f}"
    lines = [
        "# S12 fix replay", "",
        "C is the qualified fallback fixed by the completed validation-only architecture revisit. "
        "This report uses test PRs by design and is separate from S11's RQ4 tables.", "",
        "## Cohort", "",
        f"{cohort['eligible_replays']} of {cohort['starting_replays']} PR/fix replays were eligible, "
        f"covering {cohort['eligible_prs']} of {cohort['starting_prs']} starting PRs.", "",
        "| Exclusion reason | Replays |", "|---|---:|",
    ]
    lines.extend(f"| {reason} | {count} |" for reason, count in cohort["exclusions"].items())
    lines += [
        "", "## Fixed go or no-go test", "",
        "The unit is the PR. Seeds are averaged within replay, then multiple replays within PR. "
        "The Wilcoxon test is paired and two-sided; the one-member replay family has the same raw "
        "and Holm-adjusted p-value.", "",
        "| PRs | Mean real drop | Mean random drop | Difference | Wilcoxon p (Holm) | A12 | Decision |",
        "|---:|---:|---:|---:|---:|---:|---|",
        f"| {main['n_prs']} | {f(main['mean_real_drop'])} | {f(main['mean_random_drop'])} | "
        f"{f(main['mean_difference'])} | {main['wilcoxon_p_holm']:.3g} | {main['a12']:.3f} | "
        f"**{summary['decision']}** |", "",
        f"Decision consequence: **{summary['wording']}**.", "",
        "## Held-size sensitivity", "",
        f"With PR/file size and test inputs held at their original values, the mean real drop was "
        f"{f(held['mean_real_drop'])}, the matched-random drop {f(held['mean_random_drop'])}, and "
        f"their difference {f(held['mean_difference'])}. This diagnostic does not replace the fixed rule.", "",
        "## Process profiles", "",
        "C drops every process group, so these are descriptive population splits. A process swap is "
        "structurally zero and is not presented as learned evidence.", "",
        "| Profile | Group n / difference | Other n / difference |", "|---|---:|---:|",
    ]
    for row in summary["process_profiles"]:
        group, other = row["group"], row["other"]
        gd = "n/a" if group["mean_difference"] is None else f(group["mean_difference"])
        od = "n/a" if other["mean_difference"] is None else f(other["mean_difference"])
        lines.append(f"| {row['profile']} | {group['n']} / {gd} | {other['n']} / {od} |")
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clone", type=Path, default=DEFAULT_CLONE)
    parser.add_argument("--graph-dir", type=Path, default=DEFAULT_GRAPH_DIR)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUNS)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--reps", type=int, default=REPS)
    parser.add_argument("--no-cuda", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    groups = replay_groups(load_damage_lines())
    by_pr = defaultdict(list)
    for key, rows in groups.items():
        by_pr[key.pr_number].append((key, rows))
    for items in by_pr.values():
        items.sort(key=lambda item: item[0].fix)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = args.output_dir / "fix_replay_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    protocol = protocol_digest(args.run_dir)
    device = device_for(args.no_cuda)
    runs = [TrainedRun(args.run_dir / f"seed{seed}", device) for seed in SEEDS]
    clone = PRClone(args.clone)
    records = []
    try:
        for index, pr_number in enumerate(sorted(by_pr), 1):
            graph_file = args.graph_dir / f"PR_{pr_number}.pkl"
            graph_sha = _sha256(graph_file) if graph_file.is_file() else ""
            cache_file = cache_dir / f"PR_{pr_number}.json"
            record = None
            if not args.no_resume and cache_file.is_file():
                candidate = json.loads(cache_file.read_text(encoding="utf-8"))
                if candidate.get("protocol_digest") == protocol and candidate.get("graph_sha256") == graph_sha:
                    record = candidate
            if record is None:
                result = process_pr(pr_number, by_pr[pr_number], graph_file, clone, runs)
                record = {"protocol_digest": protocol, "graph_sha256": graph_sha,
                          "pr_number": pr_number, **result}
                cache_file.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            records.append(record)
            eligible = sum(row["status"] == "eligible" for row in record["cohort"])
            print(f"[{index}/{len(by_pr)}] PR {pr_number}: {eligible}/{len(record['cohort'])} eligible", flush=True)
    finally:
        clone.close()

    cohort = [row for record in records for row in record["cohort"]]
    replays = [row for record in records for row in record["replays"]]
    if len(cohort) != len(groups):
        raise RuntimeError(f"expected {len(groups)} cohort rows, found {len(cohort)}")
    eligible = sum(row["status"] == "eligible" for row in cohort)
    if len(replays) != eligible * len(SEEDS):
        raise RuntimeError(f"{eligible} eligible replays need {eligible * len(SEEDS)} seed rows, found {len(replays)}")
    _write_csv(args.output_dir / "cohort.csv", sorted(cohort, key=lambda row: (row["pr_number"], row["fix"])),
               COHORT_FIELDS)
    _write_csv(args.output_dir / "replays.csv", sorted(replays, key=lambda row: (row["pr_number"], row["fix"], row["seed"])),
               REPLAY_FIELDS)
    summary = summarise(cohort, replays, load_pr_table(), args.reps)
    summary["protocol_digest"] = protocol
    summary["model"] = {"config": "S9", "setting": "C", "seeds": list(SEEDS), "device": str(device)}
    summary["reload_max_abs_diff"] = max((record.get("reload_max_abs_diff", 0.0) for record in records), default=0.0)
    (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (args.output_dir / "summary.md").write_text(markdown(summary), encoding="utf-8")
    print(f"{summary['decision']}: {summary['cohort']['eligible_replays']} replays, "
          f"{summary['cohort']['eligible_prs']} PRs; {args.output_dir / 'summary.md'}")


if __name__ == "__main__":
    main()
