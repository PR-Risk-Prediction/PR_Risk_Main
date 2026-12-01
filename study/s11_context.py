"""Validate and aggregate S9 arm D context swaps without loading torch or graph files."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import warnings
from pathlib import Path

import numpy as np

KINDS = ("forward", "reverse", "author_any", "process_any")
SWAP_METRICS = ("flip_share", "delta", "abs_change")
AUTHOR_METRICS = ("flag_rate", "precision", "recall")
BUILD_EXCLUSIONS = {4955, 7997, 8039, 13247}
RELOAD_TOLERANCE = 1e-5


def _mean(values, axis=None):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmean(values, axis=axis)


def _number(value):
    return float(value) if np.isfinite(value) else None


def _summary(per_seed, samples):
    valid = samples[np.isfinite(samples)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        sd = np.nanstd(per_seed)
    return {"mean": _number(_mean(per_seed)), "sd": _number(sd),
            "ci": np.percentile(valid, [2.5, 97.5]).tolist() if len(valid) else [None, None],
            "valid_resamples": int(len(valid)), "defined_seeds": int(np.isfinite(per_seed).sum())}


def _donors(pr, train, table, reverse=False):
    candidates = [n for n in train if (table[n]["first_time"] == 1 if reverse else
                                     table[n]["author_login"] != table[pr]["author_login"])]
    churn = np.log1p(table[pr]["total_churn"])
    return sorted(candidates, key=lambda n: (abs(np.log1p(table[n]["total_churn"]) - churn), n))[:5]


def _read_seed(folder, run, table, test, prediction_root, expected_donors):
    seed, threshold = int(run["seed"]), float(run["threshold"])
    record_path, csv_path = folder / "run.json", folder / "swaps.csv"
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        with csv_path.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        valid = (record["config"] == "S9" and record["setting"] == "D" and record["seed"] == seed
                 and record["graph_version"] == "6.0-code-nodes" and record["n_donors"] == 5
                 and np.isfinite(record["threshold"]) and abs(record["threshold"] - threshold) < 1e-12
                 and np.isfinite(record["reload_max_abs_diff"])
                 and 0 <= record["reload_max_abs_diff"] <= RELOAD_TOLERANCE
                 and re.fullmatch(r"[0-9a-f]{64}", record["prediction_sha256"]) is not None
                 and bool(record["training_git_sha"]) and bool(record["build_info"]["pipeline_digest"]))
        if not valid:
            raise ValueError("invalid run provenance, threshold or reload error")
        train = sorted(n for n, row in table.items() if row["split"] == "train" and n not in BUILD_EXCLUSIONS)
        if "train_prs" in record and record["train_prs"] != train:
            raise ValueError("donor cohort differs from the recorded S9 training split")
        if "test_prs" in record and (len(record["test_prs"]) != len(test) or set(record["test_prs"]) != set(test)):
            raise ValueError("recorded test cohort differs from shared test PRs")
        pred = run["pred"]["test"]
        probabilities = dict(zip(map(int, pred["pr"]), map(float, pred["prob"])))
        if len(probabilities) != len(pred["pr"]) or set(probabilities) != set(test):
            raise ValueError("baseline predictions differ from the shared test cohort")
        flagged = {n for n in test if probabilities[n] >= threshold}
        if "flagged_prs" in record and (len(record["flagged_prs"]) != len(flagged) or set(record["flagged_prs"]) != flagged):
            raise ValueError("reloaded verdicts differ from stored baseline verdicts")
        verified = prediction_root is not None
        if verified:
            source = Path(prediction_root) / "gnn" / "S9" / "D" / f"seed{seed}"
            if hashlib.sha256((source / "predictions.csv").read_bytes()).hexdigest() != record["prediction_sha256"]:
                raise ValueError("source prediction hash differs")
            original = json.loads((source / "run.json").read_text(encoding="utf-8"))
            if original.get("git_sha") != record["training_git_sha"] or original.get("build_info") != record["build_info"]:
                raise ValueError("source training provenance differs")
        index = {int(pr): i for i, pr in enumerate(test)}
        values = np.full((len(KINDS), len(test), len(SWAP_METRICS)), np.nan)
        expected = {kind: {int(n) for n in test if expected_donors[kind, int(n)] and
                          (kind not in ("forward", "reverse") or ((n in flagged) == (kind == "forward")))}
                    for kind in KINDS}
        seen, parsed, baselines = {kind: set() for kind in KINDS}, {}, {}
        for row in rows:
            kind, pr = row["swap"], int(row["pr_number"])
            if kind not in KINDS or pr not in expected[kind] or pr in seen[kind]:
                raise ValueError(f"unexpected or duplicate {kind} PR {pr}")
            if int(row["seed"]) != seed or int(row["label"]) != table[pr]["label"] or int(row["first_time"]) != table[pr]["first_time"]:
                raise ValueError(f"wrong seed, label or author group for PR {pr}")
            donor_ids = [int(value) for value in row["donors"].split()]
            if donor_ids != expected_donors[kind, pr]:
                raise ValueError(f"wrong training donors for {kind} PR {pr}")
            base, swapped, absolute, flip = map(float, (row["base_prob"], row["mean_swapped_prob"], row["mean_abs_change"], row["flip_share"]))
            if not all(np.isfinite(v) and 0 <= v <= 1 for v in (base, swapped, absolute, flip)):
                raise ValueError(f"invalid swap numbers for PR {pr}")
            if abs(base - probabilities[pr]) > RELOAD_TOLERANCE + 1e-6:
                raise ValueError(f"base probability differs for PR {pr}")
            if pr in baselines and baselines[pr] != base:
                raise ValueError(f"inconsistent baseline across swaps for PR {pr}")
            baselines[pr] = base
            if absolute + 2e-6 < abs(swapped - base) or abs(flip * len(donor_ids) - round(flip * len(donor_ids))) > .00051:
                raise ValueError(f"inconsistent change or flip share for PR {pr}")
            result = [flip, swapped - base, absolute]
            values[KINDS.index(kind), index[pr]] = result
            parsed[kind, pr] = (donor_ids, result)
            seen[kind].add(pr)
        if seen != expected:
            raise ValueError("missing PR rows in one or more swap cohorts")
        for pr in seen["forward"]:
            if parsed["forward", pr] != parsed["author_any", pr]:
                raise ValueError(f"forward and author_any disagree for flagged PR {pr}")
        provenance = {"seed": seed, "prediction_sha256": record["prediction_sha256"],
                      "source_hash_verified": verified, "training_git_sha": record["training_git_sha"],
                      "pipeline_digest": record["build_info"]["pipeline_digest"],
                      "reload_max_abs_diff": record["reload_max_abs_diff"],
                      "swaps_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
                      "run_sha256": hashlib.sha256(record_path.read_bytes()).hexdigest()}
        return values, np.array([n in flagged for n in test]), provenance
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise ValueError(f"Invalid context artifacts in {folder}: {exc}") from exc


def _author_rates(flags, labels):
    n_seeds, n = flags.shape
    result = np.full((n_seeds, len(AUTHOR_METRICS)), np.nan)
    if n:
        positive, flagged = labels.sum(), flags.sum(axis=1)
        tp = (flags * labels).sum(axis=1)
        result[:, 0] = flags.mean(axis=1)
        result[:, 1] = np.divide(tp, flagged, out=np.full(n_seeds, np.nan), where=flagged > 0)
        if positive:
            result[:, 2] = tp / positive
    return result


def summarize_context(root, runs, table, test, reps=1000, prediction_root=None):
    """Read root/S9_D/seedN. runs is evaluator's dict or its D list.

    With prediction_root (the input outputs root), verify source file hashes and training metadata.
    Absent artifacts are pending. Any partially written or inconsistent artifacts fail closed.
    Every resample draws shared test PRs once, then applies each seed's conditional swap masks.
    """
    if reps < 1:
        raise ValueError("Context bootstrap reps must be positive")
    runs = runs["D"] if isinstance(runs, dict) else runs
    seeds = [int(run["seed"]) for run in runs]
    test = np.asarray(test, dtype=int)
    if not seeds or len(set(seeds)) != len(seeds) or not len(test) or len(set(test)) != len(test):
        raise ValueError("Context seeds and test PRs must be nonempty and unique")
    base = Path(root) / "S9_D"
    if not base.exists() or not any(base.iterdir()):
        return {"status": "pending", "pending": ["Arm D context swaps have not been generated."]}
    found = {p.name for p in base.glob("seed*") if p.is_dir()}
    if found != {f"seed{seed}" for seed in seeds}:
        raise ValueError(f"Partial context artifacts: expected seeds {seeds}, found {sorted(found)}")
    if any(not (base / f"seed{seed}" / filename).is_file() for seed in seeds for filename in ("swaps.csv", "run.json")):
        raise ValueError("Partial context artifacts: each requested seed needs swaps.csv and run.json")
    train = sorted(n for n, row in table.items() if row["split"] == "train" and n not in BUILD_EXCLUSIONS)
    ordinary = {int(n): _donors(int(n), train, table) for n in test}
    reverse = {int(n): _donors(int(n), train, table, reverse=True) for n in test}
    expected_donors = {(kind, int(n)): (reverse if kind == "reverse" else ordinary)[int(n)]
                       for kind in KINDS for n in test}
    loaded = [_read_seed(base / f"seed{run['seed']}", run, table, test, prediction_root, expected_donors) for run in runs]
    values = np.stack([item[0] for item in loaded], axis=1)  # kind, seed, PR, metric
    flags = np.stack([item[1] for item in loaded])
    labels = np.array([table[int(n)]["label"] for n in test])
    first = np.array([table[int(n)]["first_time"] == 1 for n in test])
    groups = {"all": np.ones(len(test), bool), "first": first, "experienced": ~first}
    swap_points = {group: _mean(values[:, :, mask, :], axis=2) for group, mask in groups.items()}
    author_points = {group: _author_rates(flags[:, mask], labels[mask]) for group, mask in groups.items()}
    swap_samples = {group: np.full((reps, len(KINDS), len(SWAP_METRICS)), np.nan) for group in groups}
    author_samples = {group: np.full((reps, len(AUTHOR_METRICS)), np.nan) for group in groups}
    rng = np.random.default_rng(0)
    for rep in range(reps):
        draw = rng.integers(0, len(test), len(test))
        for group, mask in groups.items():
            idx = draw[mask[draw]]
            swap_samples[group][rep] = _mean(_mean(values[:, :, idx, :], axis=2), axis=1)
            author_samples[group][rep] = _mean(_author_rates(flags[:, idx], labels[idx]), axis=0)
    swaps, author_groups = [], []
    for group, mask in groups.items():
        for k, kind in enumerate(KINDS):
            counts = np.isfinite(values[k][:, mask, 0]).sum(axis=1)
            swaps.append({"swap": kind, "group": group,
                          "n_by_seed": {str(seed): int(counts[i]) for i, seed in enumerate(seeds)},
                          "metrics": {metric: _summary(swap_points[group][k, :, j], swap_samples[group][:, k, j])
                                      for j, metric in enumerate(SWAP_METRICS)}})
        author_groups.append({"group": group, "n": int(mask.sum()),
                              "buggy_share": _number(labels[mask].mean()) if mask.any() else None,
                              "metrics": {metric: _summary(author_points[group][:, j], author_samples[group][:, j])
                                          for j, metric in enumerate(AUTHOR_METRICS)}})
    return {"status": "complete", "pending": [], "seeds": seeds, "n_test": int(len(test)),
            "bootstrap_reps": reps, "bootstrap_seed": 0,
            "method": "Shared PR resamples, then each seed's conditional mean, then the mean across defined seeds. Empty conditional groups are undefined, not zero.",
            "swaps": swaps, "author_groups": author_groups, "provenance": [item[2] for item in loaded]}
