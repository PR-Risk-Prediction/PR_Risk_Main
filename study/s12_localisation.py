"""S12 method/line localisation baselines for the frozen C model.

This script implements the rankers that need no source candidate generator: GNNExplainer, largest
changed location and deterministic random.  The counterfactual engine is added to the final S12 table
only after its G1--G3 search is complete.  A limited/short-epoch invocation must use ``--dry-run`` and
writes to a separate directory.

Full baseline run (GPU recommended):

    python study/s12_localisation.py

Non-reportable plumbing check:

    python study/s12_localisation.py --dry-run --limit 1 --epochs 2 --no-resume
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import math
import pickle
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Mapping, Sequence

import numpy as np
import torch
from torch_geometric.explain import Explainer
from torch_geometric.explain.algorithm import GNNExplainer

from common import DATA, OUTPUTS, REPO, SEEDS, bootstrap, load_pr_table, write_csv
from s12_dry_run import RELOAD_TOLERANCE
from s12_replay import DEFAULT_GRAPH_DIR, DamageLine, load_damage_lines
from trained import TrainedRun, device_for

from code_graph_data import code_graph_to_hetero_data
from graph_schema import AST_COLUMNS, METHOD_COLUMNS

DEFAULT_RUNS = OUTPUTS / "gnn" / "S9" / "C"
DEFAULT_OUT = OUTPUTS / "s12" / "localisation_baselines"
DRY_OUT = OUTPUTS / "s12" / "localisation_dry"
PROTOCOL = REPO / "docs" / "studies" / "S12_LOCALISATION_PROTOCOL.md"
RANKERS = ("gnnexplainer", "largest", "random")
LEVELS = ("method", "line")
METHOD_CHANGE_COLUMNS = tuple(METHOD_COLUMNS.index(f"n_{name}") for name in
                              ("inserted", "deleted", "updated", "moved"))
METHOD_FILE_SCOPE = METHOD_COLUMNS.index("is_file_scope")
AST_CHANGED_AFTER = tuple(AST_COLUMNS.index(f"action_{name}") for name in ("inserted", "updated", "moved"))

FIELDS = (
    "pr_number", "seed", "ranker", "level", "original_prob", "threshold", "n_candidates",
    "n_targets", "n_targets_total", "coverage", "target_universe_coverage", "hit1", "hit3", "mrr",
    "ranking", "model_calls", "elapsed_seconds", "error", "protocol_digest",
)
COHORT_FIELDS = (
    "pr_number", "seed", "status", "reason", "saved_prob", "reloaded_prob", "threshold",
    "n_target_lines", "n_candidate_methods", "n_candidate_lines", "protocol_digest",
)


@dataclass(frozen=True)
class MethodLocation:
    index: int
    location_id: str
    path: str
    name: str
    start_line: int
    end_line: int
    changed_nodes: int

    @property
    def span_lines(self) -> int:
        return self.end_line - self.start_line + 1


@dataclass(frozen=True)
class LineLocation:
    location_id: str
    path: str
    line: int
    changed_nodes: int
    method_changed_nodes: int


@dataclass
class LocationUniverse:
    methods: Dict[str, MethodLocation]
    lines: Dict[str, LineLocation]
    method_targets: set[str]
    line_targets: set[str]
    all_method_targets: set[str]
    all_line_targets: set[str]
    line_ast: Dict[str, tuple[int, ...]]

    def locations(self, level: str) -> Mapping[str, MethodLocation | LineLocation]:
        return self.methods if level == "method" else self.lines

    def targets(self, level: str) -> set[str]:
        return self.method_targets if level == "method" else self.line_targets

    def total_targets(self, level: str) -> set[str]:
        return self.all_method_targets if level == "method" else self.all_line_targets


class _OnData(torch.nn.Module):
    """Allow PyG's dictionary calling convention to invoke the project's HeteroData model."""

    def __init__(self, model):
        super().__init__()
        self.model = model

    def forward(self, x_dict, edge_index_dict, data):
        candidate = copy.copy(data)
        for node_type, x in x_dict.items():
            candidate[node_type].x = x
        return self.model(candidate)


def make_explainer(run: TrainedRun, epochs: int, device: torch.device) -> Explainer:
    """Build an eval-mode explainer without sharing mutable model state with scoring.

    ``Explainer`` restores its wrapper's original train/eval mode after each call.  A newly-created
    wrapper defaults to training mode, which previously put the shared frozen model back into train
    mode and enabled dropout for every later reproduction check.  Keep a separate eval-mode copy so
    explanations cannot change the model used to admit cohort rows.
    """
    model = _OnData(copy.deepcopy(run.model)).to(device).eval()
    return Explainer(
        model=model, algorithm=GNNExplainer(epochs=epochs, lr=0.01).to(device),
        explanation_type="phenomenon", node_mask_type="object", edge_mask_type=None,
        model_config=dict(mode="multiclass_classification", task_level="graph", return_type="raw"),
    )


def _span(row) -> tuple[int, int] | None:
    values = np.asarray(row).reshape(-1)
    if len(values) < 2:
        return None
    start, end = int(values[0]), int(values[1])
    return (start, end) if start >= 1 and end >= start else None


def _line_id(path: str, line: int) -> str:
    return f"{path}:{int(line)}"


def _method_id(path: str, start: int, end: int, name: str) -> str:
    return f"{path}:{start}-{end}:{name}"


def damage_by_pr(rows: Iterable[DamageLine]) -> Dict[int, set[tuple[str, int]]]:
    out: Dict[int, set[tuple[str, int]]] = defaultdict(set)
    for row in rows:
        out[int(row.pr_number)].add((row.path.replace("\\", "/"), int(row.line)))
    return dict(out)


def location_universe(graph: Mapping, damaged: set[tuple[str, int]]) -> LocationUniverse:
    """Build the fixed method/line universe and its deduplicated targets from one raw graph."""
    paths = [str(path).replace("\\", "/") for path in graph["file"].get("filenames", [])]
    method_count = int(graph["method"]["num_nodes"])
    mx = np.asarray(graph["method"]["x"], dtype=float).reshape(method_count, len(METHOD_COLUMNS))
    mspan = np.asarray(graph["method"]["span"], dtype=int).reshape(len(mx), 4)
    mfile = np.asarray(graph["method"]["file_index"], dtype=int).reshape(-1)
    names = list(graph["method"].get("names", []))

    candidates: Dict[str, MethodLocation] = {}
    all_methods: Dict[str, MethodLocation] = {}
    changed_scope_by_index: Dict[int, MethodLocation] = {}
    for index in range(len(mx)):
        span = _span(mspan[index])
        file_index = int(mfile[index])
        if span is None or not (0 <= file_index < len(paths)):
            continue
        start, end = span
        name = str(names[index]) if index < len(names) else f"method_{index}"
        changed = int(round(float(mx[index, list(METHOD_CHANGE_COLUMNS)].sum())))
        location = MethodLocation(index, _method_id(paths[file_index], start, end, name), paths[file_index],
                                  name, start, end, changed)
        if changed > 0:
            changed_scope_by_index[index] = location
        if not bool(round(float(mx[index, METHOD_FILE_SCOPE]))):
            all_methods[location.location_id] = location
            if changed > 0:
                candidates[location.location_id] = location

    def contains(method: MethodLocation, target: tuple[str, int]) -> bool:
        return method.path == target[0] and method.start_line <= target[1] <= method.end_line

    all_method_targets = {mid for mid, method in all_methods.items() if any(contains(method, row) for row in damaged)}
    method_targets = set(candidates) & all_method_targets
    all_line_targets = {_line_id(path, line) for path, line in damaged}

    ast_count = int(graph["ast"]["num_nodes"])
    ax = np.asarray(graph["ast"]["x"], dtype=float).reshape(ast_count, len(AST_COLUMNS))
    aspan = np.asarray(graph["ast"]["after_span"], dtype=int).reshape(len(ax), 4)
    afile = np.asarray(graph["ast"]["file_index"], dtype=int).reshape(-1)
    edge = np.asarray(graph[("ast", "in_method", "method")]["edge_index"], dtype=int).reshape(2, -1)
    method_of_ast = {int(ast): int(method) for ast, method in edge.T}
    line_ast: Dict[str, list[int]] = defaultdict(list)
    line_cover: Counter[str] = Counter()
    line_method_change: Dict[str, int] = defaultdict(int)
    for method in candidates.values():
        for line in range(method.start_line, method.end_line + 1):
            location_id = _line_id(method.path, line)
            line_cover.setdefault(location_id, 0)
            line_method_change[location_id] = max(line_method_change[location_id], method.changed_nodes)

    # Changed spans add file-scope lines and give the largest-line baseline its primary score.
    for ast_index in range(len(ax)):
        if not any(float(ax[ast_index, col]) > 0.5 for col in AST_CHANGED_AFTER):
            continue
        method = changed_scope_by_index.get(method_of_ast.get(ast_index, -1))
        span = _span(aspan[ast_index])
        file_index = int(afile[ast_index])
        if method is None or span is None or not (0 <= file_index < len(paths)):
            continue
        start, end = span
        path = paths[file_index]
        for line in range(start, end + 1):
            location_id = _line_id(path, line)
            line_cover[location_id] += 1
            line_method_change[location_id] = max(line_method_change[location_id], method.changed_nodes)

    # GNNExplainer may put weight on unchanged syntax inside a changed method. Keep every AST node
    # whose after-span covers a line in the common universe; max aggregation happens later.
    for ast_index in range(len(ax)):
        span = _span(aspan[ast_index])
        file_index = int(afile[ast_index])
        if span is None or not (0 <= file_index < len(paths)):
            continue
        path = paths[file_index]
        for line in range(span[0], span[1] + 1):
            location_id = _line_id(path, line)
            if location_id in line_cover:
                line_ast[location_id].append(ast_index)

    lines = {location_id: LineLocation(location_id, location_id.rsplit(":", 1)[0],
                                       int(location_id.rsplit(":", 1)[1]), int(count),
                                       int(line_method_change[location_id]))
             for location_id, count in line_cover.items()}
    line_targets = set(lines) & all_line_targets
    return LocationUniverse(candidates, lines, method_targets, line_targets, all_method_targets,
                            all_line_targets, {key: tuple(value) for key, value in line_ast.items()})


def _stable_hex(*parts) -> str:
    return hashlib.sha256("\0".join(map(str, parts)).encode("utf-8")).hexdigest()


def rank_locations(scores: Mapping[str, Sequence[float] | float], ranker: str, pr_number: int,
                   seed: int, level: str) -> list[str]:
    def components(value) -> tuple[float, ...]:
        if isinstance(value, (tuple, list, np.ndarray)):
            return tuple(float(item) for item in value)
        return (float(value),)

    return sorted(scores, key=lambda location_id: (
        *tuple(-value for value in components(scores[location_id])),
        _stable_hex(ranker, pr_number, seed, level, location_id),
    ))


def ranking_metrics(order: Sequence[str], targets: set[str]) -> tuple[int, int, float]:
    first = next((index for index, location_id in enumerate(order, 1) if location_id in targets), 0)
    return (int(first == 1), int(bool(first) and first <= 3), 1.0 / first if first else 0.0)


def baseline_scores(universe: LocationUniverse, ranker: str, pr_number: int, seed: int,
                    level: str) -> Dict[str, tuple[float, ...] | float]:
    locations = universe.locations(level)
    if ranker == "largest" and level == "method":
        return {key: (value.changed_nodes, value.span_lines) for key, value in locations.items()}
    if ranker == "largest":
        return {key: (value.changed_nodes, value.method_changed_nodes) for key, value in locations.items()}
    if ranker == "random":
        return {key: int(_stable_hex("random", pr_number, seed, level, key), 16) for key in locations}
    raise ValueError(ranker)


def gnn_scores(universe: LocationUniverse, explanation) -> Dict[str, Dict[str, float]]:
    masks = {name: value.detach().cpu().numpy().reshape(-1)
             for name, value in explanation.node_mask_dict.items()}
    method_mask = masks.get("method", np.zeros(0, dtype=float))
    ast_mask = masks.get("ast", np.zeros(0, dtype=float))
    methods = {key: float(method_mask[value.index]) if value.index < len(method_mask) else 0.0
               for key, value in universe.methods.items()}
    lines = {key: max((float(ast_mask[index]) for index in universe.line_ast.get(key, ())
                       if index < len(ast_mask)), default=0.0)
             for key in universe.lines}
    return {"method": methods, "line": lines}


def result_rows(pr_number: int, seed: int, ranker: str, universe: LocationUniverse,
                scores: Mapping[str, Mapping[str, Sequence[float] | float]], original_prob: float,
                threshold: float, model_calls: int, elapsed: float, protocol: str,
                error: str = "") -> list[dict]:
    rows = []
    for level in LEVELS:
        locations = universe.locations(level)
        targets = universe.targets(level)
        total_targets = universe.total_targets(level)
        level_scores = dict(scores.get(level, {}))
        order = rank_locations(level_scores, ranker, pr_number, seed, level) if level_scores else []
        hit1, hit3, mrr = ranking_metrics(order, targets)
        rows.append({
            "pr_number": pr_number, "seed": seed, "ranker": ranker, "level": level,
            "original_prob": round(float(original_prob), 9), "threshold": round(float(threshold), 9),
            "n_candidates": len(locations), "n_targets": len(targets), "n_targets_total": len(total_targets),
            "coverage": int(bool(order)),
            "target_universe_coverage": (len(targets) / len(total_targets)) if total_targets else 0.0,
            "hit1": hit1, "hit3": hit3, "mrr": mrr,
            "ranking": json.dumps(order, separators=(",", ":")),
            "model_calls": int(model_calls), "elapsed_seconds": round(float(elapsed), 3),
            "error": error, "protocol_digest": protocol,
        })
    return rows


def _hash_file(digest, path: Path) -> None:
    digest.update(path.relative_to(REPO).as_posix().encode() + b"\0")
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    digest.update(b"\0")


def protocol_digest(run_dir: Path, seeds: Sequence[int]) -> str:
    digest = hashlib.sha256()
    files = [Path(__file__), PROTOCOL, DATA / "kafka_damaged_lines.csv.gz"]
    for seed in seeds:
        folder = run_dir / f"seed{seed}"
        files.extend(folder / name for name in (
            "run.json", "predictions.csv", "normalisation.json", "token_vocabulary.json", "best_model.pt"
        ))
    for path in files:
        if not path.is_file():
            raise FileNotFoundError(path)
        _hash_file(digest, path)
    return digest.hexdigest()


def _saved_probability(run: TrainedRun, pr_number: int) -> float:
    test = run.predictions["test"]
    where = np.where(test["pr"] == int(pr_number))[0]
    if len(where) != 1:
        raise ValueError(f"seed {run.seed}, PR {pr_number}: missing saved test probability")
    return float(test["prob"][where[0]])


def _write_rows(path: Path, rows: Iterable[dict], fields: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(rows)


def _cache_path(cache_dir: Path, pr_number: int, seed: int, ranker: str) -> Path:
    return cache_dir / f"PR_{pr_number}_seed{seed}_{ranker}.json"


def _load_cache(path: Path, protocol: str) -> list[dict] | None:
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload["rows"] if payload.get("protocol_digest") == protocol else None


def _save_cache(path: Path, protocol: str, graph: Mapping, rows: list[dict]) -> None:
    build = graph.get("build") or {}
    payload = {
        "protocol_digest": protocol,
        "graph_identity": {key: build.get(key) for key in
                           ("schema_digest", "pipeline_digest", "config_digest", "versions_digest", "base", "head")},
        "rows": rows,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _pr_means(rows: Sequence[dict], ranker: str, level: str, field: str) -> np.ndarray:
    by_pr: Dict[int, list[float]] = defaultdict(list)
    for row in rows:
        if row["ranker"] == ranker and row["level"] == level:
            by_pr[int(row["pr_number"])].append(float(row[field]))
    return np.array([np.mean(by_pr[pr]) for pr in sorted(by_pr)], dtype=float)


def summarise(rows: Sequence[dict], cohort: Sequence[dict], *, dry_run: bool, epochs: int) -> dict:
    summary = {
        "status": "non-reportable dry run" if dry_run else "baseline rankers complete; engine pending",
        "epochs": epochs,
        "cohort": {
            "starting_pr_seed_pairs": len(cohort),
            "eligible_pr_seed_pairs": sum(row["status"] == "eligible" for row in cohort),
            "eligible_prs": len({int(row["pr_number"]) for row in cohort if row["status"] == "eligible"}),
            "exclusions": dict(sorted(Counter(row["reason"] for row in cohort
                                               if row["status"] != "eligible").items())),
        },
        "rankers": {},
    }
    for ranker in sorted({row["ranker"] for row in rows}):
        summary["rankers"][ranker] = {}
        for level in LEVELS:
            part = [row for row in rows if row["ranker"] == ranker and row["level"] == level]
            values = {field: _pr_means(rows, ranker, level, field)
                      for field in ("coverage", "hit1", "hit3", "mrr", "target_universe_coverage")}
            summary["rankers"][ranker][level] = {
                "pr_seed_rows": len(part),
                "prs": len(values["mrr"]),
                **{f"mean_{field}": float(array.mean()) if len(array) else None
                   for field, array in values.items()},
            }
    return summary


def markdown(summary: Mapping) -> str:
    cohort = summary["cohort"]
    lines = ["# S12 localisation baselines", "",
             f"Status: **{summary['status']}**. GNNExplainer used {summary['epochs']} epochs.", "",
             f"{cohort['eligible_pr_seed_pairs']} of {cohort['starting_pr_seed_pairs']} starting (PR, seed) pairs "
             f"were eligible, covering {cohort['eligible_prs']} PRs.", ""]
    if cohort["exclusions"]:
        lines += ["| Exclusion | Rows |", "|---|---:|"]
        lines += [f"| {name} | {count} |" for name, count in cohort["exclusions"].items()]
        lines.append("")
    lines += ["| Ranker | Level | PRs | Coverage | hit@1 | hit@3 | MRR | Target-universe coverage |",
              "|---|---|---:|---:|---:|---:|---:|---:|"]
    for ranker, levels in summary["rankers"].items():
        for level, row in levels.items():
            f = lambda name: "n/a" if row[name] is None else f"{row[name]:.3f}"
            lines.append(f"| {ranker} | {level} | {row['prs']} | {f('mean_coverage')} | {f('mean_hit1')} | "
                         f"{f('mean_hit3')} | {f('mean_mrr')} | {f('mean_target_universe_coverage')} |")
    lines += ["", "These are descriptive baseline results. The fixed six-test confirmatory family is not run until "
              "the counterfactual engine has completed."]
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--graph-dir", type=Path, default=DEFAULT_GRAPH_DIR)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUNS)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    parser.add_argument("--rankers", default=",".join(RANKERS))
    parser.add_argument("--epochs", type=int, default=200)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--prs", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-cuda", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    seeds = tuple(int(value) for value in args.seeds.split(",") if value)
    rankers = tuple(value.strip() for value in args.rankers.split(",") if value.strip())
    unknown = set(rankers) - set(RANKERS)
    if unknown:
        raise SystemExit(f"unknown rankers: {sorted(unknown)}")
    limited = args.limit is not None or args.prs is not None or args.epochs != 200 or seeds != SEEDS
    if limited and not args.dry_run:
        raise SystemExit("limited seeds/PRs or non-200 epochs require --dry-run")
    output_dir = args.output_dir or (DRY_OUT if args.dry_run else DEFAULT_OUT)
    output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = output_dir / "cache"

    protocol = protocol_digest(args.run_dir, seeds)
    table = load_pr_table()
    targets = damage_by_pr(load_damage_lines())
    device = device_for(args.no_cuda)
    runs = [TrainedRun(args.run_dir / f"seed{seed}", device) for seed in seeds]
    flagged: Dict[int, Dict[int, float]] = {}
    for run in runs:
        probs = dict(zip(run.predictions["test"]["pr"].tolist(), run.predictions["test"]["prob"].tolist()))
        flagged[run.seed] = {pr: probs[pr] for pr in targets if pr in probs and pr in table
                             and table[pr]["split"] == "test" and table[pr]["label"] == 1
                             and probs[pr] >= run.threshold}
    prs = sorted(set().union(*(set(values) for values in flagged.values())))
    if args.prs:
        wanted = {int(value) for value in args.prs.split(",") if value}
        prs = [pr for pr in prs if pr in wanted]
    if args.limit is not None:
        prs = prs[:args.limit]
    print(f"{len(prs)} PRs flagged by at least one requested seed; rankers {', '.join(rankers)}; device {device}",
          flush=True)

    explainers = ({run.seed: make_explainer(run, args.epochs, device) for run in runs}
                  if "gnnexplainer" in rankers else {})

    rows: list[dict] = []
    cohort: list[dict] = []
    for number, pr_number in enumerate(prs, 1):
        graph_file = args.graph_dir / f"PR_{pr_number}.pkl"
        applicable = [run for run in runs if pr_number in flagged[run.seed]]
        if not graph_file.is_file():
            for run in applicable:
                cohort.append({"pr_number": pr_number, "seed": run.seed, "status": "excluded",
                               "reason": "missing_graph", "saved_prob": flagged[run.seed], "reloaded_prob": "",
                               "threshold": run.threshold, "n_target_lines": len(targets[pr_number]),
                               "n_candidate_methods": "", "n_candidate_lines": "", "protocol_digest": protocol})
            continue
        with open(graph_file, "rb") as handle:
            raw = pickle.load(handle)
        try:
            universe = location_universe(raw, targets[pr_number])
        except Exception as exc:
            for run in applicable:
                cohort.append({"pr_number": pr_number, "seed": run.seed, "status": "excluded",
                               "reason": f"universe_error:{type(exc).__name__}",
                               "saved_prob": flagged[run.seed], "reloaded_prob": "", "threshold": run.threshold,
                               "n_target_lines": len(targets[pr_number]), "n_candidate_methods": "",
                               "n_candidate_lines": "", "protocol_digest": protocol})
            continue

        for run in applicable:
            data = code_graph_to_hetero_data(raw, bookkeeping=True)
            if data is None:
                cohort.append({"pr_number": pr_number, "seed": run.seed, "status": "excluded",
                               "reason": "candidate_has_no_files", "saved_prob": flagged[run.seed],
                               "reloaded_prob": "", "threshold": run.threshold,
                               "n_target_lines": len(targets[pr_number]),
                               "n_candidate_methods": len(universe.methods), "n_candidate_lines": len(universe.lines),
                               "protocol_digest": protocol})
                continue
            run.prepare([data])
            reloaded = float(run.score([data], batch_size=1)[0])
            saved = flagged[run.seed][pr_number]
            if abs(reloaded - saved) > RELOAD_TOLERANCE:
                cohort.append({"pr_number": pr_number, "seed": run.seed, "status": "excluded",
                               "reason": "saved_probability_reproduction_failed", "saved_prob": saved,
                               "reloaded_prob": reloaded, "threshold": run.threshold,
                               "n_target_lines": len(targets[pr_number]),
                               "n_candidate_methods": len(universe.methods), "n_candidate_lines": len(universe.lines),
                               "protocol_digest": protocol})
                continue
            cohort.append({"pr_number": pr_number, "seed": run.seed, "status": "eligible", "reason": "",
                           "saved_prob": saved, "reloaded_prob": reloaded, "threshold": run.threshold,
                           "n_target_lines": len(targets[pr_number]),
                           "n_candidate_methods": len(universe.methods), "n_candidate_lines": len(universe.lines),
                           "protocol_digest": protocol})

            for ranker in rankers:
                cache_path = _cache_path(cache_dir, pr_number, run.seed, ranker)
                cached = None if args.no_resume else _load_cache(cache_path, protocol)
                if cached is not None:
                    rows.extend(cached)
                    continue
                started = time.monotonic()
                error = ""
                calls = 0
                if ranker in ("largest", "random"):
                    scores = {level: baseline_scores(universe, ranker, pr_number, run.seed, level)
                              for level in LEVELS}
                else:
                    try:
                        torch.manual_seed(int(_stable_hex("gnnexplainer", run.seed, pr_number)[:16], 16)
                                          % (2 ** 31))
                        graph = data.to(device)
                        edges = {edge_type: edge_index for edge_type, edge_index in graph.edge_index_dict.items()
                                 if edge_index.numel() > 0}
                        target = torch.tensor([1], device=device)
                        explanation = explainers[run.seed](graph.x_dict, edges, target=target, data=graph)
                        scores = gnn_scores(universe, explanation)
                        calls = args.epochs
                    except Exception as exc:  # the row remains in the denominator as uncovered
                        scores = {level: {} for level in LEVELS}
                        error = f"{type(exc).__name__}: {exc}"
                made = result_rows(pr_number, run.seed, ranker, universe, scores, saved, run.threshold,
                                   calls, time.monotonic() - started, protocol, error)
                _save_cache(cache_path, protocol, raw, made)
                rows.extend(made)
        print(f"[{number}/{len(prs)}] PR {pr_number}: {len(universe.methods)} methods, "
              f"{len(universe.lines)} lines", flush=True)

    rows.sort(key=lambda row: (int(row["pr_number"]), int(row["seed"]), row["ranker"], row["level"]))
    cohort.sort(key=lambda row: (int(row["pr_number"]), int(row["seed"])))
    _write_rows(output_dir / "localisation_baselines.csv", rows, FIELDS)
    _write_rows(output_dir / "cohort.csv", cohort, COHORT_FIELDS)
    summary = summarise(rows, cohort, dry_run=args.dry_run, epochs=args.epochs)
    (output_dir / "summary_baselines.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (output_dir / "summary_baselines.md").write_text(markdown(summary), encoding="utf-8")
    print(markdown(summary))
    print(f"Wrote {output_dir}")


if __name__ == "__main__":
    main()
