"""Validation-only architecture revisit triggered by S11's completed readout rule.

The Kafka test results are never read here. The seven candidates complete two axes that were already
named in the design: AST mean/max/both pooling and two versus three message-passing layers. They use
arm C's inputs, with process features removed. Three seeds select at most one candidate on validation
ROC-AUC. Seeds 45 and 46 are run only after that choice is frozen.

    python study/s11_architecture.py
"""
from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from common import OUTPUTS, safe_auc

SEEDS = (42, 43, 44)
MIN_GAIN = 0.02
BASELINE = "C"
BRIDGE = "C_pr_node"
CANDIDATES = (
    "C_arch_ast_mean_L2",
    "C_arch_ast_max_L2",
    "C_arch_both_L3",
    "C_arch_ast_mean_L3",
    "C_arch_ast_max_L3",
    "C_arch_no_ast_L2",
    "C_arch_no_ast_L3",
)
# If validation AUC ties exactly, prefer fewer layers, then fewer node types,
# then mean, max and both AST pools. The complete order is fixed here rather
# than inferred from a setting name.
TIE_ORDER = (
    "C_arch_no_ast_L2",
    "C_arch_ast_mean_L2",
    "C_arch_ast_max_L2",
    "C_arch_no_ast_L3",
    "C_arch_ast_mean_L3",
    "C_arch_ast_max_L3",
    "C_arch_both_L3",
)
EXPECTED = {
    "C": ("process", "per_type", "both", 2),
    "C_pr_node": ("process", "pr_only", "both", 2),
    "C_arch_ast_mean_L2": ("process", "per_type", "mean", 2),
    "C_arch_ast_max_L2": ("process", "per_type", "max", 2),
    "C_arch_both_L3": ("process", "per_type", "both", 3),
    "C_arch_ast_mean_L3": ("process", "per_type", "mean", 3),
    "C_arch_ast_max_L3": ("process", "per_type", "max", 3),
    "C_arch_no_ast_L2": ("process,ast", "per_type", "both", 2),
    "C_arch_no_ast_L3": ("process,ast", "per_type", "both", 3),
}


@dataclass(frozen=True)
class Run:
    setting: str
    seed: int
    auc: float
    prs: tuple[int, ...]
    labels: tuple[int, ...]
    build_key: tuple[str, ...]
    path: Path


def _validation(path: Path) -> tuple[tuple[int, ...], tuple[int, ...], np.ndarray]:
    rows = []
    with (path / "predictions.csv").open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["split"] == "val":
                rows.append((int(row["pr_number"]), int(row["label"]), float(row["prob_buggy"])))
    if not rows:
        raise ValueError(f"{path}: no validation predictions")
    prs, labels, probs = zip(*rows)
    if len(set(prs)) != len(prs):
        raise ValueError(f"{path}: duplicate validation PR")
    return tuple(prs), tuple(labels), np.asarray(probs, dtype=float)


def load_run(root: Path, setting: str, seed: int) -> Run | None:
    path = root / setting / f"seed{seed}"
    record_path = path / "run.json"
    predictions = path / "predictions.csv"
    if not record_path.is_file() or not predictions.is_file():
        return None
    record = json.loads(record_path.read_text(encoding="utf-8"))
    args = record["args"]
    if int(record["seed"]) != seed:
        raise ValueError(f"{path}: seed is {record['seed']}, expected {seed}")
    expected_drop, expected_readout, expected_pool, expected_layers = EXPECTED[setting]
    actual_pool = args.get("ast_pool") or record.get("model_config", {}).get("ast_pool") or "both"
    actual = (args.get("drop_groups") or "", args.get("readout"), actual_pool, int(args.get("num_layers", 0)))
    expected = (expected_drop, expected_readout, expected_pool, expected_layers)
    if actual != expected:
        raise ValueError(f"{path}: architecture {actual}, expected {expected}")
    if not args.get("deterministic"):
        raise ValueError(f"{path}: architecture runs must be deterministic")
    build = record.get("build_info") or {}
    build_key = tuple(str(build.get(k) or "") for k in
                      ("schema_digest", "pipeline_digest", "config_digest", "versions_digest"))
    if not all(build_key):
        raise ValueError(f"{path}: missing graph-build provenance")
    prs, labels, probs = _validation(path)
    return Run(setting, seed, safe_auc(np.asarray(labels), probs), prs, labels, build_key, path)


def choose(means: dict[str, float]) -> dict[str, object]:
    """Apply the fixed gain rule to complete validation means."""
    base, bridge = means[BASELINE], means[BRIDGE]
    eligible = [name for name in CANDIDATES
                if means[name] - base >= MIN_GAIN and means[name] - bridge >= MIN_GAIN]
    order = {name: i for i, name in enumerate(TIE_ORDER)}
    selected = min(eligible, key=lambda name: (-means[name], order[name])) if eligible else None
    return {
        "selected": selected,
        "fallback": None if selected else BASELINE,
        "rule": ("select the highest mean validation ROC-AUC only when it beats both C and C_pr_node "
                 "by at least 0.02; exact ties prefer the simpler candidate"),
        "eligible": eligible,
        "gains": {name: {"over_C": means[name] - base, "over_C_pr_node": means[name] - bridge}
                  for name in CANDIDATES},
    }


def evaluate(root: Path) -> dict[str, object]:
    settings = (BASELINE, BRIDGE) + CANDIDATES
    loaded, missing = {}, []
    reference = None
    for setting in settings:
        loaded[setting] = []
        for seed in SEEDS:
            run = load_run(root, setting, seed)
            if run is None:
                missing.append(f"{setting}/seed{seed}")
                continue
            if reference is None:
                reference = (run.prs, run.labels, run.build_key)
            elif (run.prs, run.labels, run.build_key) != reference:
                raise ValueError(f"{run.path}: validation cohort, labels or graph build do not match")
            loaded[setting].append(run)
    means = {setting: float(np.mean([run.auc for run in runs])) for setting, runs in loaded.items() if runs}
    decision = None if missing else choose(means)
    return {
        "scope": "validation only; predictions.csv test rows are not read",
        "seeds": list(SEEDS),
        "minimum_gain": MIN_GAIN,
        "runs": {setting: [{"seed": run.seed, "roc_auc": run.auc, "path": str(run.path)} for run in runs]
                 for setting, runs in loaded.items()},
        "means": means,
        "missing": missing,
        "decision": decision,
    }


def markdown(record: dict[str, object]) -> str:
    lines = ["# S11 architecture revisit", "",
             "This report reads validation rows only. Kafka test predictions are not read. The grid was fixed after "
             "the original S11 readout rule triggered and before any candidate run existed.", "",
             "| Setting | Validation seeds | Mean ROC-AUC | Gain over C | Gain over C_pr_node |", "|---|---|---:|---:|---:|"]
    means = record["means"]
    for name in (BASELINE, BRIDGE) + CANDIDATES:
        runs = record["runs"].get(name, [])
        mean = means.get(name)
        if mean is None:
            lines.append(f"| {name} | pending | - | - | - |")
        else:
            gain_c = mean - means[BASELINE] if BASELINE in means else float("nan")
            gain_p = mean - means[BRIDGE] if BRIDGE in means else float("nan")
            lines.append(f"| {name} | {', '.join(str(r['seed']) for r in runs)} | {mean:.3f} | "
                         f"{gain_c:+.3f} | {gain_p:+.3f} |")
    lines += [""]
    if record["missing"]:
        lines += ["Status: pending. Missing runs: " + ", ".join(record["missing"]) + ".", ""]
    else:
        decision = record["decision"]
        if decision["selected"]:
            lines += [f"Selected on validation: `{decision['selected']}`.",
                      "Run seeds 45 and 46 for this setting before the exploratory Kafka test evaluation.", ""]
        else:
            lines += ["No candidate cleared the fixed +0.02 rule against both references.",
                      "The architecture revisit therefore keeps C only as a qualified fallback for S12. "
                      "This is not evidence that its method or AST nodes carry signal.", ""]
        lines += ["Rule: " + decision["rule"] + ".", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gnn-dir", type=Path, default=OUTPUTS / "gnn" / "S9")
    parser.add_argument("--out", type=Path, default=OUTPUTS / "s11_architecture")
    args = parser.parse_args()
    record = evaluate(args.gnn_dir)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    summary = markdown(record)
    (args.out / "summary.md").write_text(summary, encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
