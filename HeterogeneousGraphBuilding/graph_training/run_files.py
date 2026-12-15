"""
Reading a run's files: predictions.csv, and the decision threshold it implies.

Moved here from study/common.py so that trained_run.py, which reloads a run's model, does not need to
import study code: the training pipeline must not depend on the study that uses it. study/common.py
re-exports both names, so existing imports of `from common import read_predictions` keep working.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Dict, List, Tuple, Union

import numpy as np
from sklearn.metrics import matthews_corrcoef


def repo_label(owner, name) -> str:
    """How predictions.csv names a PR's repository: 'owner/name', or the name alone without an owner."""
    owner, name = (str(owner) if owner else ""), (str(name) if name else "")
    return f"{owner}/{name}" if owner and name else name


def read_predictions(path: Path) -> Dict[str, Dict[str, np.ndarray]]:
    """
    predictions.csv (split, pr_number, label, prob_buggy[, repo]) -> {split: {pr, label, prob[, repo]}}.
    Runs from before the repo column have no "repo" entry. PR numbers repeat across repositories, so a
    run over several of them is keyed by (repo, pr), see prediction_keys.
    """
    out: Dict[str, Dict[str, list]] = {}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        has_repo = "repo" in (reader.fieldnames or [])
        for row in reader:
            d = out.setdefault(row["split"], {"pr": [], "label": [], "prob": [], **({"repo": []} if has_repo else {})})
            d["pr"].append(int(row["pr_number"]))
            d["label"].append(int(row["label"]))
            d["prob"].append(float(row["prob_buggy"]))
            if has_repo:
                d["repo"].append(row["repo"])
    return {k: {kk: np.asarray(vv) for kk, vv in v.items()} for k, v in out.items()}


def spans_repos(predictions: Dict[str, Dict[str, np.ndarray]]) -> bool:
    """Whether a run's predictions cover more than one repository."""
    repos = set()
    for prediction in predictions.values():
        if "repo" in prediction:
            repos.update(prediction["repo"].tolist())
    return len(repos) > 1


def prediction_keys(prediction: Dict[str, np.ndarray], multi_repo: bool) -> List[Union[int, Tuple[str, int]]]:
    """
    The key of each row of one split: (repo, pr) for a run over several repositories, else the PR number,
    as runs over one repository were always keyed.
    """
    prs = [int(p) for p in prediction["pr"]]
    if not multi_repo:
        return prs
    return [(str(r), p) for r, p in zip(prediction["repo"].tolist(), prs)]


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
