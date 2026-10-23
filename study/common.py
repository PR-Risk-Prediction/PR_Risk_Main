"""
Shared paths, data tables and metrics for the empirical study (docs/studies/EMPIRICAL_STUDY_DESIGN.md).

Every script in study/ reads the frozen split and the PR table from here, and computes its measures
with the functions below, so that the numbers in a report can be traced to one definition.
"""

from __future__ import annotations

import csv
import gzip
import math
import os
import sys
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Sequence

import numpy as np
from sklearn.metrics import average_precision_score, matthews_corrcoef, roc_auc_score

REPO = Path(__file__).resolve().parents[1]
STUDY = REPO / "study"
SPLIT_ROOT = STUDY / "splits"                    # --pr_split_dir for train_gnn.py
KAFKA_SPLIT = SPLIT_ROOT / "apache_kafka"         # train.csv, val.csv, test.csv
DATA = STUDY / "data"                             # small tables, committed
OUTPUTS = STUDY / "outputs"                       # run outputs, not committed
GRAPHS = STUDY / "graphs"                         # graph pickles, not committed
TRAINING = REPO / "HeterogeneousGraphBuilding" / "graph_training"

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017/")
KAFKA_DB = os.getenv("PRISM_SOURCE_DB", "prism_kafka_test")

SEEDS = (42, 43, 44, 45, 46)
EFFORT = 0.20


def use_training_modules() -> None:
    """Make graph_training's modules importable (data_utils, model_definition, feature_groups)."""
    path = str(TRAINING)
    if path not in sys.path:
        sys.path.insert(0, path)


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

def _open(path: Path, mode: str):
    # .csv.gz for the large tables that are copied to the server rather than committed.
    if str(path).endswith(".gz"):
        return gzip.open(path, mode + "t", newline="", encoding="utf-8")
    return open(path, mode, newline="", encoding="utf-8")


def read_csv(path: Path) -> List[Dict[str, str]]:
    with _open(path, "r") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: Iterable[Dict], fieldnames: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _open(path, "w") as f:
        writer = csv.DictWriter(f, fieldnames=list(fieldnames))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def load_split() -> Dict[int, str]:
    """PR number -> 'train' | 'val' | 'test', from the frozen split."""
    split = {}
    for name in ("train", "val", "test"):
        path = KAFKA_SPLIT / f"{name}.csv"
        if not path.is_file():
            raise FileNotFoundError(f"{path} is missing. Run study/s0_freeze_split.py first.")
        for row in read_csv(path):
            split[int(row["pr_number"])] = name
    return split


def load_pr_table() -> Dict[int, Dict]:
    """
    One row per PR of the study: split, label, size, author group, and the stricter label once
    s3_damaged_files.py has run.
    """
    rows = {}
    for row in read_csv(DATA / "kafka_prs.csv"):
        n = int(row["pr_number"])
        rows[n] = {
            "pr_number": n,
            "split": row["split"],
            "label": int(row["label"]),
            "created_at": row["created_at"],
            "total_churn": float(row["total_churn"]),
            "n_files": int(row["n_files"]),
            "num_commits": int(row["num_commits"]),
            "author_login": row["author_login"],
            "first_time": int(row["first_time"]),
            # Further process inputs (s0_freeze_split.py), used for error rates by process profile.
            "author_prior_labelled": int(row.get("author_prior_labelled") or 0),
            "author_prior_bug_rate": float(row.get("author_prior_bug_rate") or 0.0),
            "core_contributor": int(row.get("core_contributor") or 0),
            "description_words": int(row.get("description_words") or 0),
            "bug_fix": int(row.get("bug_fix") or 0),
            "strict_keep": None,
        }
    strict = DATA / "kafka_strict_label.csv"
    if strict.is_file():
        for row in read_csv(strict):
            n = int(row["pr_number"])
            if n in rows:
                rows[n]["strict_keep"] = int(row["strict_keep"])
    return rows


def read_predictions(path: Path) -> Dict[str, Dict[str, np.ndarray]]:
    """predictions.csv (split, pr_number, label, prob_buggy) -> {split: {pr, label, prob}}."""
    out: Dict[str, Dict[str, list]] = {}
    for row in read_csv(path):
        d = out.setdefault(row["split"], {"pr": [], "label": [], "prob": []})
        d["pr"].append(int(row["pr_number"]))
        d["label"].append(int(row["label"]))
        d["prob"].append(float(row["prob_buggy"]))
    return {k: {kk: np.asarray(vv) for kk, vv in v.items()} for k, v in out.items()}


def write_predictions(path: Path, parts: Dict[str, tuple]) -> None:
    """parts: {split: (pr_numbers, labels, probs)}. Same format as train_gnn.py writes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["split", "pr_number", "label", "prob_buggy"])
        for split_name, (prs, labels, probs) in parts.items():
            for pr, label, prob in zip(prs, labels, probs):
                writer.writerow([split_name, int(pr), int(label), f"{float(prob):.6f}"])


# ---------------------------------------------------------------------------
# Metrics (design Section 6.3)
# ---------------------------------------------------------------------------

def choose_threshold(labels: np.ndarray, probs: np.ndarray) -> float:
    """
    The decision threshold, chosen on the validation split by the best MCC. The buggy share falls
    over time, so a threshold fitted on the training years would suit a buggier world (Section 6.1).
    """
    candidates = np.unique(np.round(probs, 4))
    if len(candidates) > 200:
        candidates = np.quantile(probs, np.linspace(0.0, 1.0, 201))
    best_t, best_mcc = 0.5, -2.0
    for t in candidates:
        mcc = matthews_corrcoef(labels, (probs >= t).astype(int))
        if mcc > best_mcc:
            best_t, best_mcc = float(t), mcc
    return best_t


def recall_at_effort(labels: np.ndarray, probs: np.ndarray, churn: np.ndarray,
                     effort: float = EFFORT, prs: np.ndarray | None = None) -> float:
    """
    Share of buggy PRs found after reviewing `effort` of all changed lines, reviewing PRs in order
    of score per changed line (Kamei et al. 2013; JITLine). Ties are broken by PR number.
    """
    churn = np.maximum(churn.astype(float), 1.0)
    density = probs / churn
    tiebreak = prs if prs is not None else np.arange(len(probs))
    order = np.lexsort((tiebreak, -density))
    budget = effort * churn.sum()
    spent = np.cumsum(churn[order])
    reviewed = order[spent <= budget]
    total_buggy = labels.sum()
    return float(labels[reviewed].sum() / total_buggy) if total_buggy else float("nan")


def safe_auc(labels: np.ndarray, probs: np.ndarray) -> float:
    return float(roc_auc_score(labels, probs)) if len(np.unique(labels)) > 1 else float("nan")


def safe_ap(labels: np.ndarray, probs: np.ndarray) -> float:
    return float(average_precision_score(labels, probs)) if len(np.unique(labels)) > 1 else float("nan")


def metric_set(labels: np.ndarray, probs: np.ndarray, churn: np.ndarray, threshold: float,
               prs: np.ndarray | None = None) -> Dict[str, float]:
    preds = (probs >= threshold).astype(int)
    tp = int(((preds == 1) & (labels == 1)).sum())
    flagged = int(preds.sum())
    return {
        "roc_auc": safe_auc(labels, probs),
        "pr_auc": safe_ap(labels, probs),
        "mcc": float(matthews_corrcoef(labels, preds)) if len(labels) else float("nan"),
        "recall_at_20_effort": recall_at_effort(labels, probs, churn, prs=prs),
        "flag_rate": flagged / len(labels) if len(labels) else float("nan"),
        "precision": tp / flagged if flagged else float("nan"),
        "recall": tp / labels.sum() if labels.sum() else float("nan"),
        "n": int(len(labels)),
        "buggy_share": float(labels.mean()) if len(labels) else float("nan"),
    }


def bootstrap(stat: Callable[[np.ndarray], float], n_items: int, reps: int = 1000,
              seed: int = 0) -> tuple:
    """95% percentile interval of stat(indices) over `reps` resamples of the items (Section 6.4)."""
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(reps):
        idx = rng.integers(0, n_items, n_items)
        v = stat(idx)
        if not math.isnan(v):
            values.append(v)
    if not values:
        return float("nan"), float("nan")
    return float(np.percentile(values, 2.5)), float(np.percentile(values, 97.5))


def size_quartiles(churn: np.ndarray) -> np.ndarray:
    """Quartile 1 to 4 of churn within the given PRs (Section 6.5)."""
    edges = np.quantile(churn, [0.25, 0.5, 0.75])
    return 1 + np.searchsorted(edges, churn, side="right")


def a12(x: Sequence[float], y: Sequence[float]) -> float:
    """Vargha and Delaney's A12: probability that a value from x beats one from y (ties count half)."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if not len(x) or not len(y):
        return float("nan")
    greater = (x[:, None] > y[None, :]).sum()
    ties = (x[:, None] == y[None, :]).sum()
    return float((greater + 0.5 * ties) / (len(x) * len(y)))


def holm(pvalues: Dict[str, float]) -> Dict[str, float]:
    """Holm-adjusted p-values for one family of comparisons."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    adjusted, running = {}, 0.0
    for i, (name, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * p))
        adjusted[name] = running
    return adjusted


def fmt(value: float, digits: int = 3) -> str:
    return "n/a" if value is None or (isinstance(value, float) and math.isnan(value)) else f"{value:.{digits}f}"
