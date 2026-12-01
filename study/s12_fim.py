"""Frozen G3 fill-in-the-middle gaps and Qwen completion validation for S12.

Gap placement is derived only from the already-completed factual GNNExplainer ranking.  This module
does not score a candidate and never reads a later fixing commit.  Model loading is kept out of the
module-level imports so placement and cache validation remain unit-testable without Transformers.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import pickle
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Mapping, Sequence

import numpy as np

from common import OUTPUTS
from s12_candidates import CandidateEdit, _candidate, candidate_record
from s12_controls import Mutation, Unit, _nearest_unit, _scope
from s12_replay import DEFAULT_CLONE, DEFAULT_GRAPH_DIR, CandidateGraphBuilder, PRClone
from s12_source_cache import DEFAULT_CACHE as DEFAULT_SOURCE_CACHE, SQLiteSourceCache

from ast_pipeline.parse import JavaParser, iter_named
from graph_schema import AST_COLUMNS

MODEL_ID = "Qwen/Qwen2.5-Coder-1.5B"
MODEL_REVISION = "df3ce67c0e24480f20468b6ef2894622d69eb73b"
PREFIX_TOKENS = 2000
SUFFIX_TOKENS = 500
STATEMENT_TOKENS = 64
IDENTIFIER_TOKENS = 16
TOP_METHODS = 3
GAPS_PER_METHOD = 5
IDENTIFIER = re.compile(rb"[A-Za-z_$][A-Za-z0-9_$]*")
DEFAULT_BASELINES = OUTPUTS / "s12" / "localisation_baselines"
DEFAULT_CACHE = OUTPUTS / "s12" / "fim_cache"


@dataclass(frozen=True)
class FimGap:
    gap_id: str
    kind: str
    path: str
    scope: str
    start_byte: int
    end_byte: int
    unit_start_byte: int
    unit_end_byte: int
    unit_kind: str
    start_line: int
    end_line: int
    original: bytes
    prefix: bytes
    suffix: bytes


def _gap(kind: str, path: str, scope: str, start: int, end: int, unit, source: bytes) -> FimGap:
    first = source.count(b"\n", 0, start) + 1
    last = source.count(b"\n", 0, max(start, end - 1)) + 1
    digest = hashlib.sha256()
    for value in (MODEL_ID, MODEL_REVISION, kind, path, scope, start, end,
                  source[start:end], source[:start], source[end:]):
        data = value if isinstance(value, bytes) else str(value).encode("utf-8")
        digest.update(data + b"\0")
    return FimGap(digest.hexdigest(), kind, path, scope, start, end,
                  int(unit.start_byte), int(unit.end_byte), str(unit.type), first, max(first, last),
                  source[start:end], source[:start], source[end:])


def factual_rankings(path: Path) -> Dict[tuple[int, int], dict[str, list[str]]]:
    """Read only GNNExplainer rankings from the corrected baseline CSV."""
    csv.field_size_limit(2 ** 31 - 1)
    found: Dict[tuple[int, int], dict[str, list[str]]] = {}
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["ranker"] != "gnnexplainer" or row["level"] not in ("method", "line"):
                continue
            key = (int(row["pr_number"]), int(row["seed"]))
            found.setdefault(key, {})[row["level"]] = list(json.loads(row["ranking"]))
    incomplete = [key for key, levels in found.items() if set(levels) != {"method", "line"}]
    if incomplete:
        raise ValueError(f"incomplete GNNExplainer rankings for {incomplete[:5]}")
    return found


def _node_lines(source: bytes, node) -> tuple[int, int]:
    first = source.count(b"\n", 0, node.start_byte) + 1
    last = source.count(b"\n", 0, max(node.start_byte, node.end_byte - 1)) + 1
    return first, max(first, last)


def gaps_for_pair(graph: Mapping, head_files: Mapping[str, bytes], method_order: Sequence[str],
                  line_order: Sequence[str], parser: JavaParser | None = None) -> list[FimGap]:
    """Place deterministic identifier and statement gaps in the factual top-three methods."""
    parser = parser or JavaParser(strict=True)
    paths = [str(value).replace("\\", "/") for value in graph["file"].get("filenames", [])]
    names = list(graph["method"].get("names", []))
    spans = np.asarray(graph["method"]["span"], dtype=int).reshape(int(graph["method"]["num_nodes"]), 4)
    files = np.asarray(graph["method"]["file_index"], dtype=int).reshape(-1)
    by_id = {}
    for index, (span, file_index) in enumerate(zip(spans, files)):
        if not (0 <= int(file_index) < len(paths)) or index >= len(names):
            continue
        path = paths[int(file_index)]
        name = str(names[index])
        by_id[f"{path}:{int(span[0])}-{int(span[1])}:{name}"] = (index, path, name, span)

    changed_lines: Dict[int, set[int]] = {}
    ast_count = int(graph["ast"]["num_nodes"])
    ast_x = np.asarray(graph["ast"]["x"], dtype=float).reshape(ast_count, len(AST_COLUMNS))
    ast_span = np.asarray(graph["ast"]["after_span"], dtype=int).reshape(ast_count, 4)
    action_columns = [AST_COLUMNS.index(f"action_{name}") for name in ("inserted", "updated", "moved")]
    edge = np.asarray(graph[("ast", "in_method", "method")]["edge_index"], dtype=int).reshape(2, -1)
    method_of_ast = {int(ast): int(method) for ast, method in edge.T}
    for ast_index in range(ast_count):
        if not any(float(ast_x[ast_index, col]) > 0.5 for col in action_columns):
            continue
        start, end = int(ast_span[ast_index, 0]), int(ast_span[ast_index, 1])
        method_index = method_of_ast.get(ast_index)
        if method_index is None or start < 1 or end < start:
            continue
        changed_lines.setdefault(method_index, set()).update(range(start, end + 1))

    line_rank = {value: index for index, value in enumerate(line_order)}
    gaps: Dict[str, FimGap] = {}
    for method_id in [value for value in method_order if value in by_id][:TOP_METHODS]:
        method_index, path, name, span = by_id[method_id]
        source = head_files.get(path)
        if source is None:
            continue
        parsed = parser.parse(source, path)
        if parsed is None or not parsed.parse_ok:
            continue
        method_start, method_end = int(span[2]), int(span[3])
        nodes = [node for node in iter_named(parsed.root)
                 if method_start <= node.start_byte and node.end_byte <= method_end]

        units = {}
        for node in nodes:
            unit = _nearest_unit(node)
            if unit is None or not (method_start <= unit.start_byte and unit.end_byte <= method_end):
                continue
            if _scope(parsed, unit) != name:
                continue
            units[unit.id] = unit
        ordered_units = sorted(units.values(), key=lambda node: (node.start_byte, node.end_byte))
        if not ordered_units:
            continue

        def unit_priority(unit):
            first, last = _node_lines(source, unit)
            ranks = [line_rank.get(f"{path}:{line}", len(line_rank) + line)
                     for line in range(first, last + 1)]
            return min(ranks), unit.start_byte

        factual_units = [unit for unit in ordered_units
                         if set(range(_node_lines(source, unit)[0], _node_lines(source, unit)[1] + 1))
                         & changed_lines.get(method_index, set())]
        factual_units.sort(key=unit_priority)

        # One method-entry anchor plus factual changed-unit anchors, never more than five.
        anchors = [ordered_units[0]]
        anchors.extend(unit for unit in factual_units if unit.id != ordered_units[0].id)
        seen_anchor = set()
        for unit in anchors:
            position = int(unit.start_byte)
            if position in seen_anchor or len(seen_anchor) >= GAPS_PER_METHOD:
                continue
            seen_anchor.add(position)
            gap = _gap("statement", path, name, position, position, unit, source)
            gaps.setdefault(gap.gap_id, gap)

        # Identifier gaps are restricted to the same factual units and positions already in the file.
        identifiers = [node for node in nodes if node.type == "identifier"
                       and any(unit.start_byte <= node.start_byte and node.end_byte <= unit.end_byte
                               for unit in factual_units[:GAPS_PER_METHOD])]
        identifiers.sort(key=lambda node: (
            line_rank.get(f"{path}:{_node_lines(source, node)[0]}", len(line_rank) + node.start_byte),
            node.start_byte,
        ))
        for node in identifiers[:GAPS_PER_METHOD]:
            unit = _nearest_unit(node)
            if unit is None or _scope(parsed, unit) != name:
                continue
            gap = _gap("identifier", path, name, int(node.start_byte), int(node.end_byte), unit, source)
            gaps.setdefault(gap.gap_id, gap)
    return sorted(gaps.values(), key=lambda value: value.gap_id)


def _indent(source: bytes, position: int) -> bytes:
    start = source.rfind(b"\n", 0, position) + 1
    prefix = source[start:position]
    return prefix if not prefix.strip() else b""


def _statement_prefixes(output: bytes) -> Iterable[bytes]:
    text = output.strip()
    yielded = set()
    for index, value in enumerate(text, 1):
        if value not in (ord(";"), ord("}")):
            continue
        candidate = text[:index].strip()
        if candidate and candidate not in yielded and candidate.count(b"\n") <= 2:
            yielded.add(candidate)
            yield candidate


def candidate_from_completion(gap: FimGap, output: str, source: bytes,
                              parser: JavaParser | None = None) -> CandidateEdit | None:
    """Turn one greedy FIM completion into one parse-valid, policy-sized G3 edit."""
    parser = parser or JavaParser(strict=True)
    if source[:gap.start_byte] != gap.prefix or source[gap.end_byte:] != gap.suffix:
        return None
    raw = output.encode("utf-8", "strict")
    unit = Unit(gap.path, gap.scope, gap.unit_start_byte, gap.unit_end_byte, gap.unit_kind)
    replacements: list[bytes] = []
    if gap.kind == "identifier":
        match = IDENTIFIER.match(raw.lstrip())
        if match:
            replacement = match.group(0)
            surrounding = gap.prefix + gap.suffix
            if replacement != gap.original and re.search(rb"(?<![A-Za-z0-9_$])" + re.escape(replacement) +
                                                          rb"(?![A-Za-z0-9_$])", surrounding):
                replacements.append(replacement)
    elif gap.kind == "statement":
        indent = _indent(source, gap.start_byte)
        replacements.extend(value + b"\n" + indent for value in _statement_prefixes(raw))
    else:
        raise ValueError(gap.kind)

    for replacement in replacements:
        edited = source[:gap.start_byte] + replacement + source[gap.end_byte:]
        parsed = parser.parse(edited, gap.path)
        if parsed is None or not parsed.parse_ok:
            continue
        mutation = Mutation(unit, gap.start_byte, gap.end_byte, gap.original, replacement)
        return _candidate("G3", mutation, source)
    return None


def prompt_parts(tokenizer, gap: FimGap) -> tuple[str, str, str]:
    """Return the exact token-trimmed prefix, suffix and Qwen FIM prompt."""
    prefix = gap.prefix.decode("utf-8", "strict")
    suffix = gap.suffix.decode("utf-8", "strict")
    prefix_ids = tokenizer.encode(prefix, add_special_tokens=False)[-PREFIX_TOKENS:]
    suffix_ids = tokenizer.encode(suffix, add_special_tokens=False)[:SUFFIX_TOKENS]
    prefix = tokenizer.decode(prefix_ids, skip_special_tokens=False)
    suffix = tokenizer.decode(suffix_ids, skip_special_tokens=False)
    prompt = f"<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>"
    return prefix, suffix, prompt


class QwenFim:
    """Pinned greedy Qwen FIM inference; imported lazily for laptop plan-only runs."""

    def __init__(self, *, device: str = "cuda"):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.device = torch.device(device if device == "cpu" or torch.cuda.is_available() else "cpu")
        dtype = torch.bfloat16 if self.device.type == "cuda" else torch.float32
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, revision=MODEL_REVISION)
        self.tokenizer.padding_side = "left"
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token
        self.model = AutoModelForCausalLM.from_pretrained(
            MODEL_ID, revision=MODEL_REVISION, torch_dtype=dtype,
        ).to(self.device).eval()
        stop_tokens = ("<|fim_prefix|>", "<|fim_middle|>", "<|fim_suffix|>", "<|fim_pad|>",
                       "<|repo_name|>", "<|file_sep|>", "<|im_end|>", "<|endoftext|>")
        self.stops = sorted({int(value) for value in
                             self.tokenizer.convert_tokens_to_ids(list(stop_tokens))
                             if value is not None and int(value) >= 0})

    def complete(self, gap: FimGap) -> tuple[str, str, str]:
        return self.complete_many([gap])[0]

    def complete_many(self, gaps: Sequence[FimGap]) -> list[tuple[str, str, str]]:
        if not gaps:
            return []
        kinds = {gap.kind for gap in gaps}
        if len(kinds) != 1:
            raise ValueError("a FIM batch must contain one gap kind")
        parts = [prompt_parts(self.tokenizer, gap) for gap in gaps]
        inputs = self.tokenizer([row[2] for row in parts], padding=True, return_tensors="pt").to(self.device)
        limit = IDENTIFIER_TOKENS if gaps[0].kind == "identifier" else STATEMENT_TOKENS
        with self.torch.inference_mode():
            generated = self.model.generate(
                **inputs, max_new_tokens=limit, do_sample=False, num_beams=1,
                eos_token_id=self.stops, pad_token_id=self.tokenizer.eos_token_id,
            )
        width = inputs["input_ids"].shape[1]
        completions = [self.tokenizer.decode(row[width:], skip_special_tokens=True) for row in generated]
        return [(prefix, suffix, completion)
                for (prefix, suffix, _), completion in zip(parts, completions)]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def build_plan(baseline_dir: Path, graph_dir: Path, clone_path: Path,
               source_cache: Path | None = None) -> tuple[dict, dict[str, FimGap], dict]:
    """Build the complete fixed gap plan before loading or observing any completion."""
    rankings = factual_rankings(baseline_dir / "localisation_baselines.csv")
    cohort_path = baseline_dir / "cohort.csv"
    if cohort_path.is_file():
        with open(cohort_path, newline="", encoding="utf-8") as handle:
            eligible = {(int(row["pr_number"]), int(row["seed"])) for row in csv.DictReader(handle)
                        if row["status"] == "eligible"}
        cohort_identity = {"cohort_sha256": _sha256(cohort_path)}
    else:
        summary_path = baseline_dir / "summary_baselines.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        counts = summary["cohort"]
        if counts["starting_pr_seed_pairs"] != counts["eligible_pr_seed_pairs"] or \
                counts["eligible_pr_seed_pairs"] != len(rankings):
            raise ValueError("missing cohort.csv and summary does not prove every ranked pair eligible")
        eligible = set(rankings)
        cohort_identity = {"cohort_sha256": None, "cohort_summary_sha256": _sha256(summary_path)}
    if eligible != set(rankings):
        missing = sorted(eligible - set(rankings))
        extra = sorted(set(rankings) - eligible)
        raise ValueError(f"baseline/cohort mismatch: missing={missing[:5]}, extra={extra[:5]}")

    pairs: dict[str, list[str]] = {}
    gaps: Dict[str, FimGap] = {}
    exclusions: Dict[str, str] = {}
    clone = SQLiteSourceCache(source_cache) if source_cache and source_cache.is_file() else PRClone(clone_path)
    try:
        by_pr: Dict[int, list[int]] = {}
        for pr_number, seed in sorted(eligible):
            by_pr.setdefault(pr_number, []).append(seed)
        for number, (pr_number, seeds) in enumerate(by_pr.items(), 1):
            try:
                with open(graph_dir / f"PR_{pr_number}.pkl", "rb") as handle:
                    graph = pickle.load(handle)
                builder = CandidateGraphBuilder(graph, clone)
                head = {path: value for path, value in builder.head_files.items()
                        if value is not None and path.endswith(".java")}
                for seed in seeds:
                    levels = rankings[(pr_number, seed)]
                    made = gaps_for_pair(graph, head, levels["method"], levels["line"])
                    pairs[f"{pr_number}:{seed}"] = [gap.gap_id for gap in made]
                    gaps.update((gap.gap_id, gap) for gap in made)
            except Exception as exc:
                for seed in seeds:
                    exclusions[f"{pr_number}:{seed}"] = f"{type(exc).__name__}: {exc}"
            print(f"[{number}/{len(by_pr)}] PR {pr_number}: {sum(len(pairs.get(f'{pr_number}:{s}', [])) for s in seeds)} pair-gaps",
                  flush=True)
    finally:
        clone.close()

    plan = {
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "decoding": "greedy",
        "prefix_tokens": PREFIX_TOKENS,
        "suffix_tokens": SUFFIX_TOKENS,
        "statement_tokens": STATEMENT_TOKENS,
        "identifier_tokens": IDENTIFIER_TOKENS,
        "top_methods": TOP_METHODS,
        "gaps_per_method_and_kind": GAPS_PER_METHOD,
        "baseline_sha256": _sha256(baseline_dir / "localisation_baselines.csv"),
        "eligible_pairs": len(eligible),
        "planned_pairs": len(pairs),
        "unique_gaps": len(gaps),
        "exclusions": exclusions,
        "source_cache_identity": getattr(clone, "metadata", {}).get("identity"),
        **cohort_identity,
    }
    return plan, gaps, pairs


def _record_path(output: Path, gap_id: str) -> Path:
    return output / "gaps" / f"{gap_id}.json"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", type=Path, default=DEFAULT_BASELINES)
    parser.add_argument("--graph-dir", type=Path, default=DEFAULT_GRAPH_DIR)
    parser.add_argument("--clone", type=Path, default=DEFAULT_CLONE)
    parser.add_argument("--source-cache", type=Path, default=DEFAULT_SOURCE_CACHE)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--device", choices=("cuda", "cpu"), default="cuda")
    parser.add_argument("--batch-size", type=int, default=4)
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    plan, gaps, pairs = build_plan(args.baseline_dir, args.graph_dir, args.clone, args.source_cache)
    plan_path, pairs_path = args.output_dir / "manifest.json", args.output_dir / "pairs.json"
    prior = json.loads(plan_path.read_text()) if plan_path.is_file() else None
    if prior and {key: prior.get(key) for key in plan if key != "status"} != plan:
        raise SystemExit("existing FIM cache manifest does not match the fixed plan")
    plan["status"] = "planned" if args.plan_only else "running"
    plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    pairs_path.write_text(json.dumps(pairs, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"planned {len(gaps)} unique gaps for {len(pairs)} pairs; exclusions {len(plan['exclusions'])}", flush=True)
    if args.plan_only:
        return

    if args.batch_size < 1:
        raise SystemExit("--batch-size must be positive")
    generator = QwenFim(device=args.device)
    valid = invalid = 0
    pending: Dict[str, list[FimGap]] = {"identifier": [], "statement": []}
    for gap in gaps.values():
        path = _record_path(args.output_dir, gap.gap_id)
        if path.is_file():
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("model_revision") != MODEL_REVISION:
                raise SystemExit(f"wrong revision in {path}")
            valid += int(record.get("candidate") is not None)
            invalid += int(record.get("candidate") is None)
            continue
        pending[gap.kind].append(gap)

    completed = valid + invalid
    for kind in ("statement", "identifier"):
        rows = pending[kind]
        for start in range(0, len(rows), args.batch_size):
            batch = rows[start:start + args.batch_size]
            completions = generator.complete_many(batch)
            for gap, (prefix, suffix, completion) in zip(batch, completions):
                source = gap.prefix + gap.original + gap.suffix
                candidate = candidate_from_completion(gap, completion, source)
                record = {
                    "gap_id": gap.gap_id,
                    "kind": gap.kind,
                    "path": gap.path,
                    "scope": gap.scope,
                    "model_id": MODEL_ID,
                    "model_revision": MODEL_REVISION,
                    "decoding": "greedy",
                    "prefix": prefix,
                    "suffix": suffix,
                    "completion": completion,
                    "candidate": candidate_record(candidate) if candidate is not None else None,
                }
                path = _record_path(args.output_dir, gap.gap_id)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
                valid += int(candidate is not None)
                invalid += int(candidate is None)
                completed += 1
            print(f"[{completed}/{len(gaps)}] {kind}: valid {valid}, invalid {invalid}", flush=True)

    plan.update(status="complete", valid_candidates=valid, invalid_completions=invalid)
    cache_digest = hashlib.sha256()
    for path in sorted((args.output_dir / "gaps").glob("*.json")):
        cache_digest.update(path.name.encode("ascii") + b"\0")
        cache_digest.update(path.read_bytes())
        cache_digest.update(b"\0")
    plan["cache_digest"] = cache_digest.hexdigest()
    plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    print(f"complete: {valid} valid candidates, {invalid} invalid completions", flush=True)


if __name__ == "__main__":
    main()

