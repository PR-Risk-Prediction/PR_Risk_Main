"""Run S12's frozen G1--G3 counterfactual localisation engine.

The engine keeps every corrected-baseline `(PR, seed)` pair in the denominator.  Source or rebuild
failures become uncovered rows.  It refuses an incomplete G3 cache and checkpoints each pair before
moving to the next one.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import pickle
import time
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Dict, Mapping, Sequence

import numpy as np

from common import OUTPUTS, REPO, SEEDS
from s12_candidates import (CandidateEdit, SearchResult, candidate_from_record, changed_scopes,
                            greedy_search, mutation_candidates, undo_candidates)
from s12_dry_run import RELOAD_TOLERANCE
from s12_fim import DEFAULT_CACHE as DEFAULT_FIM_CACHE, MODEL_ID, MODEL_REVISION
from s12_localisation import (FIELDS, PROTOCOL, damage_by_pr, location_universe, result_rows,
                              _saved_probability, _write_rows)
from s12_replay import (DEFAULT_CLONE, DEFAULT_GRAPH_DIR, CandidateGraphBuilder, PRClone, ReplayError,
                        load_damage_lines)
from s12_source_cache import DEFAULT_CACHE as DEFAULT_SOURCE_CACHE, SQLiteSourceCache
from trained import TrainedRun, device_for

from code_graph_data import code_graph_to_hetero_data

DEFAULT_RUNS = OUTPUTS / "gnn" / "S9" / "C"
DEFAULT_BASELINES = OUTPUTS / "s12" / "localisation_baselines"
DEFAULT_OUT = OUTPUTS / "s12" / "localisation_engine"
SEARCH_FIELDS = (
    "pr_number", "seed", "status", "reason", "original_prob", "threshold", "cleared_prob",
    "selected_ids", "selected_generators", "selected_locations", "accepted_probabilities",
    "g1_candidates", "g2_candidates", "g3_candidates", "model_calls", "candidates_considered",
    "invalid_candidates", "elapsed_seconds", "protocol_digest",
)


def baseline_pairs(path: Path) -> Dict[tuple[int, int], tuple[float, float]]:
    """One saved probability and threshold per corrected-baseline pair."""
    csv.field_size_limit(2 ** 31 - 1)
    pairs: Dict[tuple[int, int], tuple[float, float]] = {}
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            key = int(row["pr_number"]), int(row["seed"])
            value = float(row["original_prob"]), float(row["threshold"])
            if key in pairs and not np.allclose(pairs[key], value, rtol=0.0, atol=1e-12):
                raise ValueError(f"inconsistent baseline values for {key}")
            pairs[key] = value
    return pairs


class FimCache:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.manifest = json.loads((self.path / "manifest.json").read_text(encoding="utf-8"))
        if self.manifest.get("status") != "complete" or not self.manifest.get("cache_digest"):
            raise ValueError("G3 FIM cache is not complete")
        if (self.manifest.get("model_id"), self.manifest.get("model_revision")) != (MODEL_ID, MODEL_REVISION):
            raise ValueError("G3 FIM cache uses the wrong pinned model")
        records = sorted((self.path / "gaps").glob("*.json"))
        if len(records) != int(self.manifest.get("unique_gaps", -1)):
            raise ValueError("G3 FIM cache record count does not match its manifest")
        digest = hashlib.sha256()
        for record in records:
            digest.update(record.name.encode("ascii") + b"\0")
            digest.update(record.read_bytes())
            digest.update(b"\0")
        if digest.hexdigest() != self.manifest["cache_digest"]:
            raise ValueError("G3 FIM cache digest mismatch")
        self.pairs = json.loads((self.path / "pairs.json").read_text(encoding="utf-8"))

    def candidates(self, pr_number: int, seed: int) -> list[CandidateEdit]:
        out = []
        for gap_id in self.pairs.get(f"{int(pr_number)}:{int(seed)}", []):
            path = self.path / "gaps" / f"{gap_id}.json"
            row = json.loads(path.read_text(encoding="utf-8"))
            if row.get("gap_id") != gap_id or row.get("model_revision") != MODEL_REVISION:
                raise ValueError(f"invalid G3 record {path}")
            if row.get("candidate") is not None:
                out.append(candidate_from_record(row["candidate"]))
        return sorted(out, key=lambda value: value.candidate_id)


class CandidateScorer:
    """Rebuild and score edited source in bounded batches, preserving caller order."""
    def __init__(self, builder: CandidateGraphBuilder, run: TrainedRun, *, batch_size: int = 1,
                 cache_size: int = 32):
        self.builder = builder
        self.run = run
        self.batch_size = batch_size
        self.cache_size = cache_size
        self.raw_cache: OrderedDict[str, dict | None] = OrderedDict()

    @staticmethod
    def key(files: Mapping[str, bytes]) -> str:
        digest = hashlib.sha256()
        for path, value in sorted(files.items()):
            digest.update(path.encode("utf-8") + b"\0" + value + b"\0")
        return digest.hexdigest()

    def rebuild(self, files: Mapping[str, bytes]) -> dict | None:
        key = self.key(files)
        if key in self.raw_cache:
            value = self.raw_cache.pop(key)
            self.raw_cache[key] = value
            return value
        try:
            value = self.builder.build(files)
        except (ReplayError, ValueError):
            value = None
        self.raw_cache[key] = value
        while len(self.raw_cache) > self.cache_size:
            self.raw_cache.popitem(last=False)
        return value

    def __call__(self, rows: Sequence[Dict[str, bytes]]) -> list[float | None]:
        values: list[float | None] = [None] * len(rows)
        for start in range(0, len(rows), self.batch_size):
            indexes, graphs = [], []
            for index in range(start, min(start + self.batch_size, len(rows))):
                raw = self.rebuild(rows[index])
                if raw is None:
                    continue
                graph = code_graph_to_hetero_data(raw, bookkeeping=True)
                if graph is None:
                    continue
                self.run.prepare([graph])
                indexes.append(index)
                graphs.append(graph)
            if not graphs:
                continue
            scored = self.run.score(graphs, batch_size=self.batch_size)
            for index, value in zip(indexes, scored):
                values[index] = float(value) if math.isfinite(float(value)) else None
        return values


def location_scores(result: SearchResult, universe, original_prob: float) -> dict[str, dict[str, float]]:
    """Rank only a threshold-clearing answer by each accepted edit's marginal drop."""
    scores = {"method": {}, "line": {}}
    if not result.cleared:
        return scores
    previous = float(original_prob)
    for edit, probability in zip(result.selected, result.probabilities):
        drop = previous - float(probability)
        previous = float(probability)
        for location_id, method in universe.methods.items():
            if method.path == edit.path and method.name == edit.scope.signature:
                scores["method"][location_id] = max(scores["method"].get(location_id, 0.0), drop)
        for line in range(edit.start_line, edit.end_line + 1):
            location_id = f"{edit.path}:{line}"
            if location_id in universe.lines:
                scores["line"][location_id] = max(scores["line"].get(location_id, 0.0), drop)
    return scores


def _hash_file(digest, path: Path) -> None:
    digest.update(path.relative_to(REPO).as_posix().encode("utf-8") + b"\0")
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    digest.update(b"\0")


def engine_digest(baseline_dir: Path, fim: FimCache, run_dir: Path,
                  source_cache: Path | None = None) -> str:
    digest = hashlib.sha256()
    for path in (Path(__file__), REPO / "study" / "s12_candidates.py", PROTOCOL,
                 baseline_dir / "localisation_baselines.csv", fim.path / "manifest.json",
                 fim.path / "pairs.json"):
        _hash_file(digest, path)
    for seed in SEEDS:
        folder = run_dir / f"seed{seed}"
        for name in ("run.json", "predictions.csv", "normalisation.json", "token_vocabulary.json",
                     "best_model.pt"):
            _hash_file(digest, folder / name)
    if source_cache and source_cache.is_file():
        _hash_file(digest, source_cache)
    return digest.hexdigest()


def _cache_path(output: Path, pr_number: int, seed: int) -> Path:
    return output / "cache" / f"PR_{pr_number}_seed{seed}.json"


def _uncovered(pr_number: int, seed: int, original: float, threshold: float, universe,
               reason: str, protocol: str, elapsed: float = 0.0) -> tuple[list[dict], dict]:
    rows = result_rows(pr_number, seed, "engine", universe, {"method": {}, "line": {}},
                       original, threshold, 0, elapsed, protocol, reason)
    search = {key: "" for key in SEARCH_FIELDS}
    search.update(pr_number=pr_number, seed=seed, status="uncovered", reason=reason,
                  original_prob=original, threshold=threshold, model_calls=0,
                  candidates_considered=0, invalid_candidates=0,
                  elapsed_seconds=round(elapsed, 3), protocol_digest=protocol)
    return rows, search


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph-dir", type=Path, default=DEFAULT_GRAPH_DIR)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_RUNS)
    parser.add_argument("--baseline-dir", type=Path, default=DEFAULT_BASELINES)
    parser.add_argument("--fim-cache", type=Path, default=DEFAULT_FIM_CACHE)
    parser.add_argument("--clone", type=Path, default=DEFAULT_CLONE)
    parser.add_argument("--source-cache", type=Path, default=DEFAULT_SOURCE_CACHE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--no-cuda", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    if args.batch_size < 1:
        raise SystemExit("--batch-size must be positive")
    pairs = baseline_pairs(args.baseline_dir / "localisation_baselines.csv")
    fim = FimCache(args.fim_cache)
    protocol = engine_digest(args.baseline_dir, fim, args.run_dir, args.source_cache)
    targets = damage_by_pr(load_damage_lines())
    device = device_for(args.no_cuda)
    runs = {seed: TrainedRun(args.run_dir / f"seed{seed}", device) for seed in SEEDS}
    by_pr: Dict[int, list[int]] = {}
    for pr_number, seed in sorted(pairs):
        by_pr.setdefault(pr_number, []).append(seed)

    all_rows, searches = [], []
    exclusions = Counter()
    clone = (SQLiteSourceCache(args.source_cache) if args.source_cache.is_file()
             else PRClone(args.clone))
    try:
        for number, (pr_number, seeds) in enumerate(by_pr.items(), 1):
            graph_file = args.graph_dir / f"PR_{pr_number}.pkl"
            with open(graph_file, "rb") as handle:
                raw = pickle.load(handle)
            universe = location_universe(raw, targets[pr_number])
            try:
                builder = CandidateGraphBuilder(raw, clone)
                head = {path: value for path, value in builder.head_files.items()
                        if value is not None and path.endswith(".java")}
                g1 = undo_candidates(builder.base_files, head)
                g2 = mutation_candidates(head, changed_scopes(raw))
                setup_error = ""
            except Exception as exc:
                builder = None
                g1 = g2 = []
                setup_error = f"{type(exc).__name__}: {exc}"

            for seed in seeds:
                cache_path = _cache_path(args.output_dir, pr_number, seed)
                if cache_path.is_file() and not args.no_resume:
                    cached = json.loads(cache_path.read_text(encoding="utf-8"))
                    if cached.get("protocol_digest") == protocol:
                        all_rows.extend(cached["rows"])
                        searches.append(cached["search"])
                        continue
                started = time.monotonic()
                original, threshold = pairs[(pr_number, seed)]
                if setup_error:
                    rows, search = _uncovered(pr_number, seed, original, threshold, universe,
                                              setup_error, protocol, time.monotonic() - started)
                else:
                    run = runs[seed]
                    graph = code_graph_to_hetero_data(raw, bookkeeping=True)
                    run.prepare([graph])
                    reloaded = float(run.score([graph], batch_size=1)[0])
                    if abs(reloaded - original) > RELOAD_TOLERANCE:
                        rows, search = _uncovered(pr_number, seed, original, threshold, universe,
                                                  "saved_probability_reproduction_failed", protocol,
                                                  time.monotonic() - started)
                    else:
                        g3 = fim.candidates(pr_number, seed)
                        scorer = CandidateScorer(builder, run, batch_size=args.batch_size)
                        result = greedy_search(head, (("G1", g1), ("G2", g2), ("G3", g3)), scorer,
                                               original_prob=original, threshold=threshold)
                        scores = location_scores(result, universe, original)
                        elapsed = time.monotonic() - started
                        error = "" if result.cleared else result.reason
                        rows = result_rows(pr_number, seed, "engine", universe, scores, original,
                                           threshold, result.model_calls, elapsed, protocol, error)
                        selected_locations = [f"{edit.path}:{edit.start_line}-{edit.end_line}:{edit.scope.signature}"
                                              for edit in result.selected]
                        search = {
                            "pr_number": pr_number, "seed": seed,
                            "status": "cleared" if result.cleared else "uncovered",
                            "reason": result.reason, "original_prob": original, "threshold": threshold,
                            "cleared_prob": result.probabilities[-1] if result.cleared else "",
                            "selected_ids": json.dumps([edit.candidate_id for edit in result.selected]),
                            "selected_generators": json.dumps([edit.generator for edit in result.selected]),
                            "selected_locations": json.dumps(selected_locations),
                            "accepted_probabilities": json.dumps(result.probabilities),
                            "g1_candidates": len(g1), "g2_candidates": len(g2), "g3_candidates": len(g3),
                            "model_calls": result.model_calls,
                            "candidates_considered": result.candidates_considered,
                            "invalid_candidates": result.invalid_candidates,
                            "elapsed_seconds": round(elapsed, 3), "protocol_digest": protocol,
                        }
                if search["status"] != "cleared":
                    exclusions[search["reason"]] += 1
                payload = {"protocol_digest": protocol, "rows": rows, "search": search}
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
                all_rows.extend(rows)
                searches.append(search)
            print(f"[{number}/{len(by_pr)}] PR {pr_number}: G1 {len(g1)}, G2 {len(g2)}, "
                  f"cleared {sum(row['status'] == 'cleared' for row in searches if int(row['pr_number']) == pr_number)}/{len(seeds)}",
                  flush=True)
    finally:
        clone.close()

    all_rows.sort(key=lambda row: (int(row["pr_number"]), int(row["seed"]), row["level"]))
    searches.sort(key=lambda row: (int(row["pr_number"]), int(row["seed"])))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write_rows(args.output_dir / "localisation_engine.csv", all_rows, FIELDS)
    _write_rows(args.output_dir / "engine_search.csv", searches, SEARCH_FIELDS)
    summary = {
        "status": "engine complete",
        "pairs": len(searches),
        "prs": len({int(row["pr_number"]) for row in searches}),
        "cleared_pairs": sum(row["status"] == "cleared" for row in searches),
        "cleared_prs": len({int(row["pr_number"]) for row in searches if row["status"] == "cleared"}),
        "uncovered_reasons": dict(sorted(exclusions.items())),
        "model_calls": sum(int(row["model_calls"]) for row in searches),
        "protocol_digest": protocol,
        "g3_model": f"{MODEL_ID}@{MODEL_REVISION}",
    }
    (args.output_dir / "summary_engine.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()

