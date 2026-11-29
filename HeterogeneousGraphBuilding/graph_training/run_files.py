"""
Reading a run's files: predictions.csv, and the decision threshold it implies.

Moved here from study/common.py so that trained_run.py, which reloads a run's model, does not need to
import study code: the training pipeline must not depend on the study that uses it. study/common.py
re-exports both names, so existing imports of `from common import read_predictions` keep working.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Dict

import numpy as np
from sklearn.metrics import matthews_corrcoef


def read_predictions(path: Path) -> Dict[str, Dict[str, np.ndarray]]:
    """predictions.csv (split, pr_number, label, prob_buggy) -> {split: {pr, label, prob}}."""
    out: Dict[str, Dict[str, list]] = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            d = out.setdefault(row["split"], {"pr": [], "label": [], "prob": []})
            d["pr"].append(int(row["pr_number"]))
            d["label"].append(int(row["label"]))
            d["prob"].append(float(row["prob_buggy"]))
    return {k: {kk: np.asarray(vv) for kk, vv in v.items()} for k, v in out.items()}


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
