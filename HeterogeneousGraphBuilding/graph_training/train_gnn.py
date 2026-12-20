"""
Heterogeneous Graph Neural Network Training Script

This script trains a heterogeneous GNN model for PR bug prediction using
PyTorch Geometric.

Features:
- Loads heterogeneous graphs from pickle files or MongoDB
- Time-based train/val/test split to prevent temporal leakage
- Heterogeneous GNN with multiple node types
- Supports both graph-level classification (PR buggy/non-buggy)
- Comprehensive metrics and checkpointing

Usage:

How to use:
Setup 1: Custom Repos (Cross-Project) Train on Repo A, Validate on Repo B, Test on Repo C.

python3 train_gnn.py \
    --train_dir "../graphs/repo_A" \
    --val_dir "../graphs/repo_B" \
    --test_dir "../graphs/repo_C"

You can also combine repos: --train_dir "../graphs/repo_A,../graphs/repo_B"

For Example for setup 2 Train on Kafka, Flink, Hadoop, Hbase, Beam, Validate on Camel , Test on Hibernate, Wildfly

python3 HeterogeneousGraphBuilding/graph_training/train_gnn.py \
    --epochs 100 \
    --batch_size 16 \
    --train_dir "graphs/apache_beam,graphs/apache_flink,graphs/apache_hadoop,graphs/apache_hbase,graphs/apache_kafka" \
    --val_dir "graphs/apache_camel" \
    --test_dir "graphs/hibernate_hibernate-orm,graphs/wildfly_wildfly"


Setup 2: All Repos (Stratified Split) Train, validate, and test on all repos mixed together (default behavior).

python3 HeterogeneousGraphBuilding/graph_training/train_gnn.py \
    --epochs 100 \
    --batch_size 16 \
    --graph_dir "graphs/apache_beam,graphs/apache_camel,graphs/apache_flink,graphs/apache_hadoop,graphs/apache_hbase,graphs/apache_kafka,graphs/hibernate_hibernate-orm,graphs/wildfly_wildfly"

"""

import torch
import torch.nn as nn
from torch_geometric.loader import DataLoader
from torch.optim import Adam
from torch.optim.lr_scheduler import ReduceLROnPlateau
import numpy as np
import os
import logging
import argparse
import csv
import hashlib
import json
import pickle
import random
import subprocess
import time
from pathlib import Path
from collections import defaultdict

from batching import NodeLimitBatchSampler, graph_sizes
from code_graph_data import (CODE_GRAPH_VERSION, LOADER_VERSION, node_widths, shared_config_digest)
from graph_schema import (extras, extras_digest, graph_edge_types, graph_node_types, numeric_columns,
                          numeric_widths)
from data_utils import (
    PRGraphDataset,
    stratified_split,
    time_based_split,
    load_db_name_map,
)
from feature_groups import (
    apply_column_mask,
    apply_feature_mask,
    apply_normalisation,
    column_mask,
    fit_code_text,
    fit_normalisation,
    groups_to_drop,
    read_feature_spec,
)
from model_definition import HeteroGNN
from model_train import train_epoch, evaluate
from model_util import FocalLoss, load_checkpoint
from run_files import repo_label
from token_vocabulary import TOKEN_NODE_TYPES, TokenVocabulary
import model_config as cfg

from sklearn.metrics import (
    confusion_matrix,
    classification_report,
    precision_score,
    recall_score,
    f1_score,
    precision_recall_curve,
    roc_curve,
    roc_auc_score,
    average_precision_score,
)

# Plotting (headless-safe)
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _HAS_MPL = True
except Exception:
    plt = None
    _HAS_MPL = False

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_GRAPH_DIR = BASE_DIR / "graphs" / "apache_kafka"
DEFAULT_PR_SPLIT_DIR = BASE_DIR / "experimental_data_V2"
KNOWN_REPO_KEYS = (
    "beam",
    "camel",
    "flink",
    "hadoop",
    "hbase",
    "hibernate",
    "kafka",
    "wildfly",
)


def _default_num_workers() -> int:
    """Conservative DataLoader worker default tuned for larger CPU machines."""
    cpu = os.cpu_count() or 1
    return max(2, min(16, int(cpu * 0.45)))


def _loader_kwargs(args, device: torch.device) -> dict:
    kwargs = {
        'num_workers': args.num_workers,
    }
    if device.type == 'cuda' and not args.no_pin_memory:
        kwargs['pin_memory'] = True
    if args.num_workers > 0:
        kwargs['persistent_workers'] = not args.no_persistent_workers
        kwargs['prefetch_factor'] = args.prefetch_factor
    return kwargs


def _normalize_pr_number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _canonical_repo_key(value: str | None) -> str:
    if value is None:
        return ""
    cleaned = "".join(ch.lower() for ch in str(value) if ch.isalnum())
    if cleaned.startswith("apache"):
        cleaned = cleaned[len("apache") :]
    for key in KNOWN_REPO_KEYS:
        if key in cleaned:
            return key
    return cleaned


def _resolve_split_csv(project_dir: Path, split_name: str) -> Path:
    candidates = [
        project_dir / f"{split_name}.csv.bak",
        project_dir / f"{split_name}.csv",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f"Missing split file for '{split_name}' in {project_dir}. "
        "Expected train/val/test.csv.bak (or .csv)."
    )


def _load_pr_id_set(csv_path: Path) -> set[int]:
    pr_ids = set()
    with csv_path.open("r", newline="") as f:
        reader = csv.DictReader(f)
        if "pr_number" not in (reader.fieldnames or []):
            raise ValueError(f"{csv_path} missing 'pr_number' column")
        for row in reader:
            pr_num = _normalize_pr_number(row.get("pr_number"))
            if pr_num is not None:
                pr_ids.add(pr_num)
    return pr_ids


def split_by_pr_csv(dataset: PRGraphDataset, split_root: str):
    """
    Split graphs by explicit PR-number lists from split_root/<repo>/{train,val,test}.csv(.bak).
    """
    split_root_path = Path(split_root)
    if not split_root_path.is_dir():
        raise FileNotFoundError(f"--pr_split_dir not found: {split_root_path}")

    split_id_map: dict[str, dict[str, set[int]]] = {}
    for project_dir in sorted(p for p in split_root_path.iterdir() if p.is_dir()):
        repo_key = _canonical_repo_key(project_dir.name)
        split_id_map[repo_key] = {
            "train": _load_pr_id_set(_resolve_split_csv(project_dir, "train")),
            "val": _load_pr_id_set(_resolve_split_csv(project_dir, "val")),
            "test": _load_pr_id_set(_resolve_split_csv(project_dir, "test")),
        }

    if not split_id_map:
        raise ValueError(f"No split directories found in {split_root_path}")

    train_data, val_data, test_data = [], [], []
    missing_repo_keys = set()
    unknown_split_graphs = []
    seen_prs_by_repo = defaultdict(set)
    seen_split_prs_by_repo = defaultdict(lambda: {"train": set(), "val": set(), "test": set()})

    for graph in dataset.graphs:
        if graph is None:
            continue
        repo_key = _canonical_repo_key(getattr(graph, "repo_name", None))
        pr_num = _normalize_pr_number(getattr(graph, "pr_number", None))
        if repo_key not in split_id_map:
            missing_repo_keys.add(repo_key or "<missing_repo_name>")
            continue
        if pr_num is None:
            unknown_split_graphs.append(
                f"{getattr(graph, 'repo_name', '?')}#{getattr(graph, 'pr_number', None)}"
            )
            continue

        seen_prs_by_repo[repo_key].add(pr_num)
        in_train = pr_num in split_id_map[repo_key]["train"]
        in_val = pr_num in split_id_map[repo_key]["val"]
        in_test = pr_num in split_id_map[repo_key]["test"]
        membership_count = int(in_train) + int(in_val) + int(in_test)

        if membership_count > 1:
            raise ValueError(
                f"PR {repo_key}#{pr_num} appears in multiple split files under {split_root_path}"
            )
        if membership_count == 0:
            continue
        if in_train:
            train_data.append(graph)
            seen_split_prs_by_repo[repo_key]["train"].add(pr_num)
        elif in_val:
            val_data.append(graph)
            seen_split_prs_by_repo[repo_key]["val"].add(pr_num)
        else:
            test_data.append(graph)
            seen_split_prs_by_repo[repo_key]["test"].add(pr_num)

    if missing_repo_keys:
        raise ValueError(
            "Some loaded graphs have repo_name values that cannot be matched to "
            f"folders in {split_root_path}: {sorted(missing_repo_keys)}"
        )

    if unknown_split_graphs:
        logger.warning(
            "Skipped %s graphs with non-integer/missing pr_number (first 5: %s)",
            len(unknown_split_graphs),
            unknown_split_graphs[:5],
        )

    # Coverage diagnostics: split PRs that don't exist in loaded graph dirs.
    for repo_key, splits in split_id_map.items():
        missing_train = splits["train"] - seen_split_prs_by_repo[repo_key]["train"]
        missing_val = splits["val"] - seen_split_prs_by_repo[repo_key]["val"]
        missing_test = splits["test"] - seen_split_prs_by_repo[repo_key]["test"]
        if missing_train or missing_val or missing_test:
            logger.warning(
                "Missing graphs for repo=%s from split CSVs: train=%s, val=%s, test=%s",
                repo_key,
                len(missing_train),
                len(missing_val),
                len(missing_test),
            )

    if not train_data or not val_data or not test_data:
        raise ValueError(
            "PR-CSV split produced empty split(s). "
            f"Train={len(train_data)}, Val={len(val_data)}, Test={len(test_data)}"
        )

    logger.info(
        "PR-CSV split: Train=%s, Val=%s, Test=%s",
        len(train_data),
        len(val_data),
        len(test_data),
    )
    return train_data, val_data, test_data


# def time_based_split(
#     dataset: PRGraphDataset,
#     train_ratio: float = 0.7,
#     val_ratio: float = 0.15,
#     test_ratio: float = 0.15
# ) -> Tuple[List[HeteroData], List[HeteroData], List[HeteroData]]:
#     """
#     Time-based split to prevent temporal leakage
    
#     PRs are sorted by PR number (which correlates with creation time),
#     then split sequentially into train/val/test.
    
#     Args:
#         dataset: PRGraphDataset
#         train_ratio: Ratio for training set
#         val_ratio: Ratio for validation set
#         test_ratio: Ratio for test set
        
#     Returns:
#         (train_data, val_data, test_data)
#     """
#     # Sort by PR number
#     sorted_graphs = sorted(dataset.graphs, key=lambda g: g.pr_number)
    
#     n = len(sorted_graphs)
#     train_end = int(n * train_ratio)
#     val_end = train_end + int(n * val_ratio)
    
#     train_data = sorted_graphs[:train_end]
#     val_data = sorted_graphs[train_end:val_end]
#     test_data = sorted_graphs[val_end:]
    
#     logger.info(f"Time-based split: Train={len(train_data)}, Val={len(val_data)}, Test={len(test_data)}")
    
#     # Print label distribution per split
#     for split_name, split_data in [('Train', train_data), ('Val', val_data), ('Test', test_data)]:
#         labels = [g.y.item() for g in split_data]
#         unique, counts = np.unique(labels, return_counts=True)
#         dist = dict(zip(unique.tolist(), counts.tolist()))
#         buggy_ratio = dist.get(1, 0) / len(split_data) * 100
#         logger.info(f"{split_name} - Buggy: {dist.get(1, 0)}, Non-buggy: {dist.get(0, 0)} ({buggy_ratio:.1f}% buggy)")
    
#     return train_data, val_data, test_data


def _build_key(dataset):
    """
    What folders trained together must share: the graph version and, for version 6, the build. The
    configuration is compared without the entries that name the repository, so that one run can train on
    several repositories built the same way.
    """
    info = getattr(dataset, "build_info", None) or {}
    return (getattr(dataset, "graph_version", None), info.get("schema_digest"), info.get("pipeline_digest"),
            shared_config_digest(info), info.get("versions_digest"), extras_digest(info))


def _check_unique_prs(graphs) -> None:
    """A PR loaded twice, as when one repository's folder is given twice, would sit in its split twice."""
    seen, repeated = set(), []
    for g in graphs:
        pr = _normalize_pr_number(getattr(g, "pr_number", None))
        if pr is None:
            continue
        key = (_canonical_repo_key(getattr(g, "repo_name", None)), pr)
        if key in seen:
            repeated.append(key)
        seen.add(key)
    if repeated:
        raise ValueError(f"{len(repeated)} PRs were loaded more than once, for example {repeated[:3]}. "
                         "Give each repository's graphs once.")


def _metrics_by_repo(details) -> dict:
    """Test results of each repository in a run over several, beside the overall ones."""
    repos = list(details.get("repos") or [])
    labels, probs, preds = (np.asarray(details[k]) for k in ("labels", "probs", "preds"))
    out = {}
    for repo in sorted(set(repos)):
        rows = np.array([r == repo for r in repos])
        y = labels[rows]
        both = len(np.unique(y)) > 1
        out[repo] = {
            "n": int(rows.sum()), "buggy": int(y.sum()),
            "auc": float(roc_auc_score(y, probs[rows])) if both else None,
            "average_precision": float(average_precision_score(y, probs[rows])) if both else None,
            "f1": float(f1_score(y, preds[rows], pos_label=1, zero_division=0)),
        }
    return out


def _repo_counts(graphs) -> dict:
    """Graphs per repository, for the run record."""
    counts = defaultdict(int)
    for g in graphs:
        counts[repo_label(getattr(g, "repo_owner", None), getattr(g, "repo_name", None))] += 1
    return dict(sorted(counts.items()))


def load_dataset_from_dirs(dir_string, args):
    """
    Load graphs from comma-separated directories into a single PRGraphDataset.
    """
    if not dir_string:
        return None

    graph_dirs = dir_string.split(',') if ',' in dir_string else [dir_string]
    resolved_graph_dirs = []
    
    for graph_dir in graph_dirs:
        graph_dir = graph_dir.strip()
        graph_path = Path(graph_dir)
        if graph_path.is_dir() and list(graph_path.glob("PR_*.pkl")):
            resolved_graph_dirs.append(graph_path)
            continue

        if graph_path.is_dir():
            subdirs = [p for p in graph_path.iterdir() if p.is_dir()]
            for subdir in subdirs:
                if list(subdir.glob("PR_*.pkl")):
                    resolved_graph_dirs.append(subdir)

    if not resolved_graph_dirs:
        raise FileNotFoundError(
            f"No PR_*.pkl files found under: {dir_string}"
        )

    all_graphs = []
    dataset_ref = None
    
    for graph_path in resolved_graph_dirs:
        logger.info(f"Loading from: {graph_path}")
        temp_dataset = PRGraphDataset(
            graph_dir=str(graph_path),
            mongo_uri=args.mongo_uri,
            db_name=args.db_name,
            collection_name=args.collection_name,
            use_mongo=args.use_mongo
        )
        if dataset_ref is not None and _build_key(temp_dataset) != _build_key(dataset_ref):
            raise ValueError(
                f"{graph_path} was not built like the folders before it (graph version, code, "
                "configuration or tool versions differ)."
            )
        all_graphs.extend(temp_dataset.graphs)
        if dataset_ref is None:
            dataset_ref = temp_dataset
            
    if dataset_ref:
        _check_unique_prs(all_graphs)
        dataset_ref.graphs = all_graphs
        return dataset_ref
    return None


def _resolve_graph_dirs(dir_string: str) -> list[Path]:
    graph_dirs = dir_string.split(',') if ',' in dir_string else [dir_string]
    resolved_graph_dirs: list[Path] = []
    for graph_dir in graph_dirs:
        graph_dir = graph_dir.strip()
        graph_path = Path(graph_dir)
        if graph_path.is_dir() and list(graph_path.glob("PR_*.pkl")):
            resolved_graph_dirs.append(graph_path)
            continue
        if graph_path.is_dir():
            for subdir in [p for p in graph_path.iterdir() if p.is_dir()]:
                if list(subdir.glob("PR_*.pkl")):
                    resolved_graph_dirs.append(subdir)
    return resolved_graph_dirs


def _dataset_signature(source_dirs: str, args) -> str:
    """
    Build a stable signature so cache is invalidated when source graphs change.
    """
    hasher = hashlib.sha256()
    hasher.update(f"use_mongo={int(args.use_mongo)}|source={source_dirs}".encode("utf-8"))
    if args.use_mongo:
        hasher.update(
            f"|mongo={args.mongo_uri}|db={args.db_name}|col={args.collection_name}".encode("utf-8")
        )
        return hasher.hexdigest()

    resolved_dirs = _resolve_graph_dirs(source_dirs)
    for graph_dir in sorted(resolved_dirs, key=lambda p: str(p)):
        hasher.update(f"|dir={graph_dir}".encode("utf-8"))
        if (graph_dir / "build_config.json").is_file():
            # Version 6 folders only: a change to how code_graph_to_hetero_data reads them must
            # invalidate a cache, the way a change to the graph files themselves already does.
            hasher.update(f"|code-loader={LOADER_VERSION}".encode("utf-8"))
        for pkl_path in sorted(graph_dir.glob("PR_*.pkl"), key=lambda p: str(p)):
            try:
                stat = pkl_path.stat()
                hasher.update(
                    f"|f={pkl_path}|s={stat.st_size}|m={stat.st_mtime_ns}".encode("utf-8")
                )
            except OSError:
                hasher.update(f"|f={pkl_path}|missing=1".encode("utf-8"))
    return hasher.hexdigest()


def _load_dataset_with_cache(source_dirs: str, args):
    cache_file = getattr(args, "dataset_cache_file", None)
    if not cache_file:
        return load_dataset_from_dirs(source_dirs, args)

    cache_path = Path(cache_file)
    signature = _dataset_signature(source_dirs, args)

    if cache_path.is_file() and not args.refresh_dataset_cache:
        try:
            with cache_path.open("rb") as f:
                payload = pickle.load(f)
            if payload.get("signature") == signature and payload.get("dataset") is not None:
                dataset = payload["dataset"]
                logger.info("Loaded dataset from cache: %s (graphs=%s)", cache_path, len(dataset))
                return dataset
            logger.info("Dataset cache is stale; reloading from source graphs.")
        except Exception as exc:
            logger.warning("Failed to read dataset cache %s (%s). Rebuilding...", cache_path, exc)

    dataset = load_dataset_from_dirs(source_dirs, args)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with cache_path.open("wb") as f:
            pickle.dump({"signature": signature, "dataset": dataset}, f, protocol=pickle.HIGHEST_PROTOCOL)
        logger.info("Saved dataset cache: %s", cache_path)
    except Exception as exc:
        logger.warning("Failed to save dataset cache %s (%s). Continuing without cache.", cache_path, exc)
    return dataset


def resolve_source_dir_string(args) -> str:
    """
    Resolve the effective comma-separated source directories for graph loading.
    """
    if args.train_dir or args.val_dir or args.test_dir:
        source_dirs = [d for d in [args.train_dir, args.val_dir, args.test_dir] if d]
        return ",".join(source_dirs)
    return args.graph_dir


def load_source_dataset(args):
    """
    Load source graphs once; caller can reuse the returned dataset across runs.
    """
    source_dirs = resolve_source_dir_string(args)
    if args.train_dir or args.val_dir or args.test_dir:
        logger.info("Using source graphs from explicit directories")
    else:
        logger.info("Using source graphs from --graph_dir")
    logger.info(f"Loading source graphs from: {source_dirs}")
    return _load_dataset_with_cache(source_dirs, args)


def _choose_threshold_for_precision(labels, probs, target_precision):
    """
    Choose the threshold that achieves at least target_precision and maximizes recall.
    If no threshold meets the target, fall back to the highest precision (then recall).
    """
    thresholds = np.linspace(0.0, 1.0, 101)
    best = None
    best_recall = -1.0

    for t in thresholds:
        preds = (probs >= t).astype(int)
        prec = precision_score(labels, preds, pos_label=1, zero_division=0)
        rec = recall_score(labels, preds, pos_label=1, zero_division=0)
        if prec >= target_precision and rec > best_recall:
            best_recall = rec
            best = (t, prec, rec)

    if best is not None:
        return best[0], best[1], best[2], True

    # Fallback: maximize precision, then recall
    best_prec = -1.0
    best_rec = -1.0
    best_t = 0.5
    for t in thresholds:
        preds = (probs >= t).astype(int)
        prec = precision_score(labels, preds, pos_label=1, zero_division=0)
        rec = recall_score(labels, preds, pos_label=1, zero_division=0)
        if prec > best_prec or (prec == best_prec and rec > best_rec):
            best_prec = prec
            best_rec = rec
            best_t = t

    return best_t, best_prec, best_rec, False


# ============================================================================
# Main Training Loop
# ============================================================================

def _git_sha() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=BASE_DIR, capture_output=True, text=True, check=True
        ).stdout.strip()
    except Exception:
        return None


def _write_predictions(path, split_name, details, mode="a"):
    """
    One row per PR, so every study metric can be recomputed later from this file. PR numbers repeat across
    repositories, so the last column names each row's repository (owner/name).
    """
    new_file = not os.path.exists(path) or mode == "w"
    repos = details.get("repos") or [""] * len(details["pr_numbers"])
    with open(path, mode, newline="") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(["split", "pr_number", "label", "prob_buggy", "repo"])
        for pr, label, prob, repo in zip(details["pr_numbers"], details["labels"], details["probs"], repos):
            writer.writerow([split_name, pr, int(label), f"{float(prob):.6f}", repo])


def parse_relation_aggr(text: str | None) -> dict[str, str]:
    """Relation and aggregation pairs, such as in_method=max,child_of=mean, as a dict."""
    out = {}
    for part in (text or "").split(","):
        if part.strip():
            relation, _, aggr = part.partition("=")
            out[relation.strip()] = aggr.strip()
    return out


def parse_token_k(text: str | None) -> dict[str, int] | None:
    """Sub-tokens per node: None for auto (the training split's 99th percentile), else method=16,ast=6 as a dict."""
    if text is None or text.strip().lower() == "auto":
        return None
    k = {name.strip(): int(v) for name, _, v in (part.partition("=") for part in text.split(",")) if name.strip()}
    if set(k) != set(TOKEN_NODE_TYPES):
        raise ValueError(f"--token_k needs both node types, for example method=16,ast=6 (got {text!r})")
    return k


def resolve_feature_spec(path: str, build_info: dict) -> dict:
    """
    A feature spec file against the columns these graphs hold: what it keeps, and the columns it removes as
    indices per node type. Refuses a spec that adds PR columns the graphs were built without.
    """
    spec = read_feature_spec(path)
    missing = [n for n in spec["add"]["pr"] if n not in extras(build_info)["pr_columns"]]
    if missing:
        raise ValueError(f"{path} adds PR columns the graphs do not hold: {missing}. Build the graphs with them "
                         "first (model-study, representations/pr-extras).")
    return {"path": str(path), **spec, "removed": column_mask(numeric_columns(build_info), spec["keep"])}


def code_model_options(args, node_feature_dims: dict, build_info: dict, vocabulary) -> dict:
    """HeteroGNN's code-node arguments for the node types that are left after masking."""
    return {
        "edge_types": [e for e in graph_edge_types(build_info)
                       if e[0] in node_feature_dims and e[2] in node_feature_dims],
        "hidden_dims": {"ast": args.ast_hidden_dim} if "ast" in node_feature_dims else None,
        "relation_aggr": parse_relation_aggr(args.relation_aggr),
        "num_kinds": int(build_info["kind_vocabulary_size"]) if "ast" in node_feature_dims else None,
        "kind_dim": args.kind_dim,
        "token_vocab_size": vocabulary.size if vocabulary is not None else None,
        "token_dim": args.token_dim,
        "ast_pool": args.ast_pool,
    }


def main(args, seed=None, dataset=None):
    """Main training function.

    With --deterministic, PyTorch may use only kernels that give the same result every time, so a seed
    repeats exactly on the GPU too. Without it, the model's scatter sums, max aggregation and token
    EmbeddingBag add up in an order that changes between runs: two seed-42 smoke runs of S9 on the server
    differed by up to 0.011 in probability (27 November 2026). The earlier setting is restored after the
    run, for callers that train more than once in one process."""
    if not getattr(args, "deterministic", False):
        return _train(args, seed, dataset)
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")   # cuBLAS repeats exactly only with this
    previous = torch.are_deterministic_algorithms_enabled()
    torch.use_deterministic_algorithms(True)
    try:
        return _train(args, seed, dataset)
    finally:
        torch.use_deterministic_algorithms(previous)


def _train(args, seed=None, dataset=None):
    if seed is None:
        seed = cfg.SEED
    started = time.time()

    # Set random seeds. Deterministic kernels so that the same seed gives the same model.
    random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    np.random.seed(seed)
    torch.backends.cudnn.deterministic = True
    torch.backends.cudnn.benchmark = False

    # A checkpoint left by an earlier run in the same folder must never be read back as this
    # run's model, which is what happened when no epoch improved on the starting score.
    os.makedirs(args.checkpoint_dir, exist_ok=True)
    for stale in ("best_model.pt", "predictions.csv", "run.json", "normalisation.json", "token_vocabulary.json"):
        stale_path = os.path.join(args.checkpoint_dir, stale)
        if os.path.exists(stale_path):
            os.remove(stale_path)

    # Device
    device = torch.device('cuda' if torch.cuda.is_available() and not args.no_cuda else 'cpu')
    logger.info(f"Using device: {device}")
    
    # Load dataset(s)
    logger.info("Loading dataset...")
    
    if dataset is None:
        dataset = load_source_dataset(args)
    else:
        logger.info("Reusing preloaded dataset from source graphs")

    logger.info(f"Total graphs before validation: {len(dataset)}")
    train_data, val_data, test_data = None, None, None

    # Version 6 graphs carry method and ast nodes. Everything below that depends on it is switched on
    # here, and a run on legacy graphs takes exactly the path it always took.
    code_nodes = getattr(dataset, "graph_version", None) == CODE_GRAPH_VERSION
    build_info = getattr(dataset, "build_info", None) or {}
    if code_nodes and any(getattr(g, "_normalised", False) for g in dataset.graphs):
        raise RuntimeError(
            "These graphs were already normalised by an earlier run in this process. "
            "Train code-node graphs one seed per process (--seed)."
        )
    if args.readout is None:
        args.readout = cfg.CODE_READOUT if code_nodes else cfg.READOUT
    checked_types = list(graph_node_types(build_info)) if code_nodes else ['pr', 'commit', 'file', 'author']
    # How many numeric columns each node type starts with, when the build declares more than the schema.
    widths = numeric_widths(build_info) if code_nodes else None
    spec_path = getattr(args, "feature_spec", None)
    feature_spec = resolve_feature_spec(spec_path, build_info) if spec_path else None

    # ========================================================================
    # FEATURE DIMENSION VALIDATION (for both explicit and stratified splits)
    # ========================================================================
    
    # Get node feature dimensions from first graph
    sample_graph = dataset[0]
    node_feature_dims = {}
    for node_type in checked_types:
        if node_type in sample_graph.node_types:
            x = sample_graph[node_type].x
            # Handle both 1D (single node) and 2D (multiple nodes) cases
            if x.dim() == 1:
                node_feature_dims[node_type] = x.shape[0]
            else:
                node_feature_dims[node_type] = x.shape[1]
    logger.info(f"Node feature dimensions: {node_feature_dims}")
    
    # Verify feature dimensions are consistent across all graphs
    logger.info("Verifying feature dimension consistency across dataset...")
    inconsistent_graphs = []
    inconsistent_details = []
    
    for i, graph in enumerate(dataset.graphs if hasattr(dataset, 'graphs') else dataset):
        for node_type in checked_types:
            if node_type in graph.node_types:
                x = graph[node_type].x
                expected_dim = node_feature_dims[node_type]
                actual_dim = x.shape[0] if x.dim() == 1 else x.shape[1]
                
                if actual_dim != expected_dim:
                    inconsistent_graphs.append(i)
                    pr_num = getattr(graph, 'pr_number', i)
                    inconsistent_details.append(
                        f"  Graph {i} (PR #{pr_num}): {node_type} has {actual_dim} features, expected {expected_dim}"
                    )
                    break
    
    if inconsistent_graphs:
        logger.warning(f"\n{'='*80}")
        logger.warning(f"⚠ Found {len(inconsistent_graphs)} graphs with inconsistent feature dimensions!")
        logger.warning(f"{'='*80}")
        
        # Show first 10 inconsistent graphs
        for detail in inconsistent_details[:10]:
            logger.warning(detail)
        if len(inconsistent_details) > 10:
            logger.warning(f"  ... and {len(inconsistent_details) - 10} more")
        
        logger.warning("\nThis usually means:")
        logger.warning("  1. Some graphs were built WITHOUT --use-embeddings flag")
        logger.warning("  2. Embedding generation failed silently for some PRs")
        logger.warning("\nFiltering out incompatible graphs...")
        
        # Filter dataset
        if hasattr(dataset, 'graphs'):
            dataset.graphs = [g for i, g in enumerate(dataset.graphs) if i not in inconsistent_graphs]
        else:
            # For list of graphs
            valid_graphs = [g for i, g in enumerate(dataset) if i not in inconsistent_graphs]
            if hasattr(dataset, '__class__') and hasattr(dataset.__class__, '__init__'):
                # Try to recreate dataset with valid graphs only
                logger.warning("Dataset type doesn't support in-place filtering. Please rebuild graphs consistently.")
                raise ValueError(
                    f"Found {len(inconsistent_graphs)} graphs with inconsistent dimensions. "
                    "Please rebuild all graphs with the SAME settings (with or without --use-embeddings)."
                )
        
        logger.warning(f"✓ Removed {len(inconsistent_graphs)} incompatible graphs")
        logger.warning(f"✓ Remaining graphs: {len(dataset.graphs if hasattr(dataset, 'graphs') else dataset)}")
        logger.warning(f"{'='*80}\n")
        
    else:
        logger.info("✓ All feature dimensions are consistent")
    if code_nodes and node_feature_dims != node_widths(build_info):
        # The build record says whether the PR, commit and file nodes carry the 768 text embedding columns.
        raise ValueError(f"Version 6 graphs must have widths {node_widths(build_info)}, got {node_feature_dims}")
    
    # ========================================================================
    # CREATE SPLITS (if using graph_dir)
    # ========================================================================
    
    db_name_map = load_db_name_map(args.db_name_map)

    if args.split_strategy == "pr_csv":
        logger.info(
            "Performing PR-CSV split on %s validated graphs (split dir: %s)",
            len(dataset),
            args.pr_split_dir,
        )
        train_data, val_data, test_data = split_by_pr_csv(
            dataset,
            split_root=args.pr_split_dir,
        )
    elif args.split_strategy == "stratified":
        logger.info("Performing stratified split on %s validated graphs...", len(dataset))
        train_data, val_data, test_data = stratified_split(
            dataset,
            train_ratio=args.train_ratio,
            val_ratio=args.val_ratio,
            test_ratio=args.test_ratio,
            seed=seed,
        )
    else:
        logger.info("Performing time-based split on %s validated graphs...", len(dataset))
        train_data, val_data, test_data = time_based_split(
            dataset,
            train_ratio=args.train_ratio,
            val_ratio=args.val_ratio,
            test_ratio=args.test_ratio,
            mongo_uri=args.mongo_uri,
            db_name=args.db_name,
            use_mongo_fallback=True,
            db_name_map=db_name_map,
        )
    
    # ========================================================================
    # NORMALISE AND MASK (statistics from the training split only)
    # ========================================================================

    norm_stats = None
    standardize_text = getattr(args, "standardize_code_text", False)
    if standardize_text and args.normalize != "train":
        raise ValueError("--standardize_code_text needs --normalize train: its statistics come from the training split")
    if args.normalize == "train":
        norm_stats = fit_normalisation(train_data, widths)
        if standardize_text:
            fitted = fit_code_text(train_data, norm_stats, widths)
            if not fitted:
                raise ValueError("--standardize_code_text: these graphs hold no embedding of the code")
            logger.info("Standardised each embedding column of the code's text on: %s", ", ".join(fitted))
        for graph in list(train_data) + list(val_data) + list(test_data):
            apply_normalisation(graph, norm_stats)
        with open(os.path.join(args.checkpoint_dir, "normalisation.json"), "w") as f:
            json.dump(norm_stats, f)
        logger.info("Normalised numeric features with statistics fitted on %s training graphs", len(train_data))
    elif code_nodes:
        logger.warning("Version 6 graphs without --normalize train: method and ast counts reach thousands")

    dropped_groups = groups_to_drop(
        (args.drop_groups or "").split(","),
        (args.keep_groups or "").split(",") if args.keep_groups else None,
        code_nodes=code_nodes,
        extra_types=tuple(extras(build_info)["node_types"]) if code_nodes else (),
    )

    # The token vocabulary is fitted on the training split, like the normalisation, and every graph gets
    # its token ids before the groups are removed.
    vocabulary, token_coverage = None, None
    if code_nodes and "identifiers" not in dropped_groups and not {"method", "ast"} <= set(dropped_groups):
        vocabulary = TokenVocabulary.fit(train_data, size=args.token_vocab_size, k=parse_token_k(args.token_k))
        vocabulary.save(Path(args.checkpoint_dir) / "token_vocabulary.json")
        for graph in list(train_data) + list(val_data) + list(test_data):
            vocabulary.apply(graph)
        token_coverage = {name: vocabulary.coverage(data)
                          for name, data in (("train", train_data), ("val", val_data), ("test", test_data))}
        logger.info("Token vocabulary: %s ids, tokens per node %s, coverage %s",
                    vocabulary.size, vocabulary.k, token_coverage)
        # The ids are all the model needs. A saved dataset cache keeps the raw tokens.
        for graph in list(train_data) + list(val_data) + list(test_data):
            if "code_tokens" in graph:
                del graph.code_tokens

    if dropped_groups:
        for graph in list(train_data) + list(val_data) + list(test_data):
            apply_feature_mask(graph, dropped_groups, widths)
        logger.info("Removed feature groups: %s", dropped_groups)
    if feature_spec and feature_spec["removed"]:
        for graph in list(train_data) + list(val_data) + list(test_data):
            apply_column_mask(graph, feature_spec["removed"])
        names = numeric_columns(build_info)
        if args.normalize != "train":
            logger.warning("A feature spec without --normalize train zeroes raw values, not the training mean")
        logger.info("Feature spec %s removed: %s", spec_path,
                    {t: [names[t][i] for i in columns] for t, columns in feature_spec["removed"].items()})
    if code_nodes:
        node_feature_dims = {t: w for t, w in node_feature_dims.items() if t not in dropped_groups}

    # ========================================================================
    # CREATE DATA LOADERS
    # ========================================================================

    # Class weights come from the training split alone. They were computed over the whole
    # dataset, which let the test labels shape the loss.
    train_labels = [int(g.y.item()) for g in train_data]
    label_dist = {0: train_labels.count(0), 1: train_labels.count(1)}
    logger.info(f"Label distribution (training split): {label_dist}")

    dl_kwargs = _loader_kwargs(args, device)
    logger.info(
        "DataLoader settings: num_workers=%s, prefetch_factor=%s, pin_memory=%s, persistent_workers=%s",
        args.num_workers,
        args.prefetch_factor if args.num_workers > 0 else 0,
        bool(dl_kwargs.get('pin_memory', False)),
        bool(dl_kwargs.get('persistent_workers', False)),
    )
    if code_nodes:
        def node_limited(data, shuffle):
            sampler = NodeLimitBatchSampler(
                graph_sizes(data), batch_size=args.batch_size, max_nodes=args.max_batch_nodes, shuffle=shuffle,
                generator=torch.Generator().manual_seed(seed) if shuffle else None,
            )
            return DataLoader(data, batch_sampler=sampler, **dl_kwargs)

        train_loader = node_limited(train_data, True)
        val_loader = node_limited(val_data, False)
        test_loader = node_limited(test_data, False)
        logger.info("Batches per epoch, at most %s graphs and %s nodes each: train %s, val %s, test %s",
                    args.batch_size, args.max_batch_nodes, len(train_loader), len(val_loader), len(test_loader))
    else:
        train_loader = DataLoader(
            train_data, batch_size=args.batch_size, shuffle=True,
            generator=torch.Generator().manual_seed(seed), **dl_kwargs
        )
        val_loader = DataLoader(
            val_data, batch_size=args.batch_size, shuffle=False, **dl_kwargs
        )
        test_loader = DataLoader(
            test_data, batch_size=args.batch_size, shuffle=False, **dl_kwargs
        )
    
    # Initialize model
    model = HeteroGNN(
        node_feature_dims=node_feature_dims,
        hidden_dim=args.hidden_dim,
        num_layers=args.num_layers,
        num_classes=2,
        dropout=args.dropout,
        conv_type=args.conv_type,
        sage_aggr=args.sage_aggr,
        readout=args.readout,
        **(code_model_options(args, node_feature_dims, build_info, vocabulary) if code_nodes else {}),
    ).to(device)

    
    logger.info(f"Model: {model}")
    logger.info(f"Total parameters: {sum(p.numel() for p in model.parameters()):,}")
    
    # Optimizer and scheduler
    optimizer = Adam(
        model.parameters(),
        lr=args.lr,
        weight_decay=args.weight_decay,
    )
    scheduler = ReduceLROnPlateau(
        optimizer, mode='max', factor=0.5, patience=5
    )
    
    # Loss function (handle class imbalance)
    if args.use_focal_loss:
        # Focal Loss - prevents mode collapse, focuses on hard examples
        buggy_count = label_dist.get(1, 0)
        non_buggy_count = label_dist.get(0, 0)
        
        alpha = torch.tensor(
            [1.0, non_buggy_count / (buggy_count + 1e-6)],
            dtype=torch.float32,
            device=device,
        )
        criterion = FocalLoss(alpha=alpha, gamma=args.focal_gamma)
        
        logger.info(
            "Using Focal Loss with alpha=%s, gamma=%s",
            alpha.cpu().numpy(),
            args.focal_gamma,
        )
    elif args.class_weight:
        # Standard weighted cross-entropy
        buggy_count = label_dist.get(1, 0)
        non_buggy_count = label_dist.get(0, 0)
        
        weight = torch.tensor(
            [1.0, non_buggy_count / (buggy_count + 1e-6)],
            dtype=torch.float32,
            device=device,
        )
        criterion = nn.CrossEntropyLoss(weight=weight)
        
        logger.info(f"Using AUTO class weights: {weight.cpu().numpy()}")
        
    else:
        # No weighting
        criterion = nn.CrossEntropyLoss()
        logger.info("Using standard Cross-Entropy Loss (no class weighting)")
    
    # Create checkpoint directory
    os.makedirs(args.checkpoint_dir, exist_ok=True)
    
    # Training loop. Starting below any reachable F1 means the first epoch always writes a
    # checkpoint, so a run whose F1 never rises above 0 still evaluates its own model.
    best_val_f1 = -1.0
    best_epoch = None
    patience_counter = 0
    epoch_seconds = []
    if device.type == 'cuda':
        torch.cuda.reset_peak_memory_stats(device)
    
    logger.info("Starting training...")
    for epoch in range(1, args.epochs + 1):
        logger.info(f"\nEpoch {epoch}/{args.epochs}")
        epoch_started = time.time()
        
        # Train
        train_loss, train_acc = train_epoch(model, train_loader, optimizer, criterion, device)
        logger.info(f"Train Loss: {train_loss:.4f}, Train Acc: {train_acc:.4f}")
        
        # Validate
        val_metrics = evaluate(model, val_loader, criterion, device)
        logger.info(
            f"Val Loss: {val_metrics['loss']:.4f}, "
            f"Val Acc: {val_metrics['accuracy']:.4f}, "
            f"Val F1 (buggy): {val_metrics['f1']:.4f}, "
            f"Val PR-AUC (buggy): {val_metrics['pr_auc']:.4f}, "
            f"Val ROC-AUC: {val_metrics['auc']:.4f}"
        )
        
        epoch_seconds.append(round(time.time() - epoch_started, 2))

        # Learning rate scheduling (use PR-AUC)
        scheduler.step(val_metrics['f1'])
        
        # Save best model based on F1
        if val_metrics['f1'] > best_val_f1:
            best_val_f1 = val_metrics['f1']
            best_epoch = epoch
            patience_counter = 0
            
            checkpoint_path = os.path.join(args.checkpoint_dir, 'best_model.pt')
            torch.save({
                'epoch': epoch,
                'model_state_dict': model.state_dict(),
                'optimizer_state_dict': optimizer.state_dict(),
                'val_f1': best_val_f1,
                'val_recall': val_metrics['recall'],
                **({'model_config': model.config} if code_nodes else {}),
            }, checkpoint_path)
            logger.info(f"Saved best model to {checkpoint_path} (F1: {best_val_f1:.4f}, Recall: {val_metrics['recall']:.4f})")
        else:
            patience_counter += 1
        
        # Early stopping (optional)
        if (not args.no_early_stopping) and patience_counter >= args.patience:
            logger.info(f"Early stopping triggered after {epoch} epochs")
            break
    
    # Load best model and evaluate on test set
    logger.info("\nEvaluating best model on test set...")
    checkpoint = load_checkpoint(
        os.path.join(args.checkpoint_dir, 'best_model.pt'),
        device
    )
    model.load_state_dict(checkpoint['model_state_dict'])

    # Optional threshold selection to balance precision/recall
    threshold = None
    if args.decision_threshold is not None and args.target_precision is not None:
        logger.warning(
            "Both --decision_threshold and --target_precision set; "
            "using --decision_threshold."
        )

    if args.decision_threshold is not None:
        threshold = float(args.decision_threshold)
        logger.info("Using manual decision threshold: %.2f", threshold)
    elif args.target_precision is not None:
        val_details = evaluate(
            model, val_loader, criterion, device, return_details=True
        )
        val_labels = val_details.get('labels')
        val_probs = val_details.get('probs')
        if val_labels is not None and val_probs is not None:
            threshold, prec, rec, met_target = _choose_threshold_for_precision(
                val_labels, val_probs, args.target_precision
            )
            if met_target:
                logger.info(
                    "Selected threshold %.2f for target precision %.2f "
                    "(val precision=%.4f, recall=%.4f)",
                    threshold,
                    args.target_precision,
                    prec,
                    rec,
                )
            else:
                logger.warning(
                    "Target precision %.2f not reachable; using best precision "
                    "threshold %.2f (val precision=%.4f, recall=%.4f)",
                    args.target_precision,
                    threshold,
                    prec,
                    rec,
                )
        else:
            logger.warning(
                "Unable to compute threshold (missing val probs). Using default."
            )

    test_metrics = evaluate(
        model,
        test_loader,
        criterion,
        device,
        return_details=True,
        threshold=threshold,
    )
    report = test_metrics.get('classification_report')
    cm = test_metrics.get('confusion_matrix')
    labels_np = test_metrics.get('labels')
    probs_np = test_metrics.get('probs')

    # Compute PR/ROC curves
    roc_path = None
    pr_path = None
    avg_precision = None
    if labels_np is not None and probs_np is not None and len(np.unique(labels_np)) > 1:
        fpr, tpr, _ = roc_curve(labels_np, probs_np)
        precision, recall, _ = precision_recall_curve(labels_np, probs_np)
        avg_precision = average_precision_score(labels_np, probs_np)

        roc_path = os.path.join(args.checkpoint_dir, 'roc_curve.png')
        pr_path = os.path.join(args.checkpoint_dir, 'pr_curve.png')

        if _HAS_MPL:
            fig, ax = plt.subplots(figsize=(6, 5))
            ax.plot(fpr, tpr, label=f"AUC = {test_metrics['auc']:.4f}")
            ax.plot([0, 1], [0, 1], linestyle='--', color='gray')
            ax.set_xlabel("False Positive Rate")
            ax.set_ylabel("True Positive Rate")
            ax.set_title("ROC Curve")
            ax.legend(loc="lower right")
            fig.tight_layout()
            fig.savefig(roc_path, dpi=200)
            plt.close(fig)

            fig, ax = plt.subplots(figsize=(6, 5))
            ax.plot(recall, precision, label=f"AP = {avg_precision:.4f}")
            ax.set_xlabel("Recall")
            ax.set_ylabel("Precision")
            ax.set_title("Precision-Recall Curve")
            ax.legend(loc="lower left")
            fig.tight_layout()
            fig.savefig(pr_path, dpi=200)
            plt.close(fig)
        else:
            curve_data_path = os.path.join(args.checkpoint_dir, 'curve_data.npz')
            np.savez(
                curve_data_path,
                fpr=fpr,
                tpr=tpr,
                precision=precision,
                recall=recall
            )
            logger.warning(
                f"Matplotlib not available; saved curve data to {curve_data_path}"
            )
    else:
        logger.warning("ROC/PR curves not generated (single-class test set or missing probabilities).")

    logger.info("\n" + "="*50)
    logger.info("TEST SET RESULTS")
    logger.info("="*50)
    logger.info(f"Test Loss: {test_metrics['loss']:.4f}")
    logger.info(f"Test Accuracy: {test_metrics['accuracy']:.4f}")
    logger.info(f"Test Precision: {test_metrics['precision']:.4f}")
    logger.info(f"Test Recall: {test_metrics['recall']:.4f}")
    logger.info(f"Test F1: {test_metrics['f1']:.4f}")
    logger.info(f"Test AUC: {test_metrics['auc']:.4f}")
    if avg_precision is not None:
        logger.info(f"Test Average Precision: {avg_precision:.4f}")
    if cm is not None:
        logger.info("Confusion Matrix (rows=true, cols=pred):")
        logger.info(f"[[{cm[0,0]}, {cm[0,1]}], [{cm[1,0]}, {cm[1,1]}]]")
    if report is not None:
        for class_name in ['non-buggy', 'buggy']:
            if class_name in report:
                r = report[class_name]
                logger.info(
                    f"{class_name} - Precision: {r['precision']:.4f}, "
                    f"Recall: {r['recall']:.4f}, "
                    f"F1: {r['f1-score']:.4f}, "
                    f"Support: {int(r['support'])}"
                )
        for avg_key in ['macro avg', 'weighted avg']:
            if avg_key in report:
                r = report[avg_key]
                logger.info(
                    f"{avg_key} - Precision: {r['precision']:.4f}, "
                    f"Recall: {r['recall']:.4f}, "
                    f"F1: {r['f1-score']:.4f}, "
                    f"Support: {int(r['support'])}"
                )
    if roc_path is not None:
        logger.info(f"ROC curve saved to {roc_path}")
    if pr_path is not None:
        logger.info(f"PR curve saved to {pr_path}")
    logger.info("="*50)
    
    # Save test results
    results_file = os.path.join(args.checkpoint_dir, 'test_results.txt')
    with open(results_file, 'w') as f:
        f.write("="*50 + "\n")
        f.write("TEST SET RESULTS\n")
        f.write("="*50 + "\n")
        if threshold is not None:
            f.write(f"decision_threshold: {threshold:.2f}\n")
        f.write(f"loss: {test_metrics['loss']:.4f}\n")
        f.write(f"accuracy: {test_metrics['accuracy']:.4f}\n")
        f.write(f"precision: {test_metrics['precision']:.4f}\n")
        f.write(f"recall: {test_metrics['recall']:.4f}\n")
        f.write(f"f1: {test_metrics['f1']:.4f}\n")
        f.write(f"auc: {test_metrics['auc']:.4f}\n")
        if avg_precision is not None:
            f.write(f"average_precision: {avg_precision:.4f}\n")

        if cm is not None:
            f.write("\nConfusion Matrix (rows=true, cols=pred):\n")
            f.write(f"[[{cm[0,0]}, {cm[0,1]}], [{cm[1,0]}, {cm[1,1]}]]\n")

        if report is not None:
            f.write("\nPer-class metrics:\n")
            for class_name in ['non-buggy', 'buggy']:
                if class_name in report:
                    r = report[class_name]
                    f.write(
                        f"{class_name} - precision: {r['precision']:.4f}, "
                        f"recall: {r['recall']:.4f}, "
                        f"f1: {r['f1-score']:.4f}, "
                        f"support: {int(r['support'])}\n"
                    )
            f.write("\nAverages:\n")
            for avg_key in ['macro avg', 'weighted avg']:
                if avg_key in report:
                    r = report[avg_key]
                    f.write(
                        f"{avg_key} - precision: {r['precision']:.4f}, "
                        f"recall: {r['recall']:.4f}, "
                        f"f1: {r['f1-score']:.4f}, "
                        f"support: {int(r['support'])}\n"
                    )

        if roc_path is not None:
            f.write(f"\nROC curve: {roc_path}\n")
        if pr_path is not None:
            f.write(f"PR curve: {pr_path}\n")
    
    logger.info(f"Test results saved to {results_file}")

    # Per-PR predictions for validation and test, and a record of the run.
    predictions_path = os.path.join(args.checkpoint_dir, "predictions.csv")
    val_details = evaluate(model, val_loader, criterion, device, return_details=True)
    _write_predictions(predictions_path, "val", val_details, mode="w")
    _write_predictions(predictions_path, "test", test_metrics, mode="a")
    run_record = {
        "seed": seed,
        "git_sha": _git_sha(),
        "args": {k: v for k, v in vars(args).items()},
        "dropped_groups": dropped_groups,
        **({"feature_spec": feature_spec} if feature_spec else {}),
        "node_feature_dims": node_feature_dims,
        "n_train": len(train_data),
        "n_val": len(val_data),
        "n_test": len(test_data),
        "train_label_distribution": label_dist,
        "best_epoch": best_epoch,
        "best_val_f1": best_val_f1,
        "test": {k: float(test_metrics[k]) for k in ("accuracy", "precision", "recall", "f1", "auc")},
        "test_average_precision": None if avg_precision is None else float(avg_precision),
        "seconds": round(time.time() - started, 1),
        "repos": _repo_counts(list(train_data) + list(val_data) + list(test_data)),
    }
    if len(run_record["repos"]) > 1:
        run_record["test_by_repo"] = _metrics_by_repo(test_metrics)
    if code_nodes:
        run_record.update({
            "graph_version": CODE_GRAPH_VERSION,
            "build_info": build_info,
            "model_config": model.config,
            "token_coverage": token_coverage,
            "batches_per_epoch": len(train_loader),
            "epoch_seconds": epoch_seconds,
            "peak_gpu_mb": round(torch.cuda.max_memory_allocated(device) / 1e6, 1) if device.type == 'cuda' else None,
        })
    with open(os.path.join(args.checkpoint_dir, "run.json"), "w") as f:
        json.dump(run_record, f, indent=2, default=str)
    logger.info("Predictions saved to %s, run record to run.json", predictions_path)

    # Return test metrics for multi-seed evaluation
    return {
        'loss': test_metrics['loss'],
        'accuracy': test_metrics['accuracy'],
        'precision': test_metrics['precision'],
        'recall': test_metrics['recall'],
        'f1': test_metrics['f1'],
        'auc': test_metrics['auc']
    }


# ============================================================================
# CLI
# ============================================================================

def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Train Heterogeneous GNN for PR Bug Prediction')
    
    # Data
    parser.add_argument('--graph_dir', type=str, 
                       default=str(DEFAULT_GRAPH_DIR),
                       help='Directory containing graph pickle files')
    parser.add_argument('--use_mongo', action='store_true',
                       help='Load graphs from MongoDB instead of pickle files')
    parser.add_argument('--mongo_uri', type=str,
                       default='mongodb://localhost:27017/',
                       help='MongoDB connection URI')
    parser.add_argument('--db_name', type=str,
                       default='prism_kafka_test',
                       help='MongoDB database name')
    parser.add_argument(
        '--db_name_map',
        type=str,
        default=None,
        help='JSON string or file path mapping repo->db for time-based split'
    )
    parser.add_argument('--collection_name', type=str,
                       default='Hetero_Graphs_apache_kafka',
                       help='MongoDB collection name')
    
    # Explicit Split Arguments
    parser.add_argument('--train_dir', type=str, default=None,
                       help='Explicit directory for training graphs (overrides graph_dir split)')
    parser.add_argument('--val_dir', type=str, default=None,
                       help='Explicit directory for validation graphs')
    parser.add_argument('--test_dir', type=str, default=None,
                       help='Explicit directory for test graphs')
    
    # Split ratios
    parser.add_argument('--train_ratio', type=float, default=0.7,
                       help='Training set ratio')
    parser.add_argument('--val_ratio', type=float, default=0.15,
                       help='Validation set ratio')
    parser.add_argument('--test_ratio', type=float, default=0.15,
                       help='Test set ratio')
    parser.add_argument(
        '--split_strategy',
        type=str,
        default='time',
        choices=['stratified', 'time', 'pr_csv'],
        help='Split strategy (default: time). Use pr_csv to read PR IDs from --pr_split_dir.'
    )
    parser.add_argument(
        '--pr_split_dir',
        type=str,
        default=str(DEFAULT_PR_SPLIT_DIR),
        help='Root folder containing per-repo train/val/test CSVs (used when --split_strategy=pr_csv)'
    )
    parser.add_argument(
        '--dataset_cache_file',
        type=str,
        default=None,
        help='Optional pickle cache file to reuse loaded dataset across separate runs'
    )
    parser.add_argument(
        '--refresh_dataset_cache',
        action='store_true',
        help='Ignore existing dataset cache and rebuild it from source graphs'
    )
    
    # Other
    parser.add_argument('--checkpoint_dir', type=str, default='checkpoints',
                       help='Directory to save checkpoints')
    parser.add_argument('--no_cuda', action='store_true',
                       help='Disable CUDA')
    parser.add_argument('--deterministic', action='store_true',
                       help='Use only GPU kernels that repeat exactly, so the same seed gives the same run. '
                            'Somewhat slower. The study passes it for version 6 graphs')
    
    # Model hyperparameters (override model_config defaults)
    parser.add_argument('--hidden_dim', type=int, default=cfg.HIDDEN_DIM)
    parser.add_argument('--num_layers', type=int, default=cfg.NUM_LAYERS)
    parser.add_argument('--dropout', type=float, default=cfg.DROPOUT)
    parser.add_argument(
        '--conv_type',
        type=str,
        default=cfg.CONV_TYPE,
        choices=['sage', 'gat'],
    )
    parser.add_argument(
        '--sage_aggr',
        type=str,
        default=cfg.SAGE_AGGR,
        choices=['mean', 'max', 'lstm'],
        help='Aggregator for SAGEConv (used when conv_type=sage)',
    )
    parser.add_argument(
        '--readout',
        type=str,
        default=None,
        choices=['pr_only', 'per_type'],
        help=(
            'How the graph is reduced to one vector. pr_only reads the main PR '
            'node alone, which is the inherited behaviour and the default for '
            'legacy graphs. per_type pools every node type separately, is '
            'required for method/ast nodes to contribute at all, and is the '
            'default for version 6 graphs.'
        ),
    )

    # Code nodes (graph version 6, docs/studies/S9_BUILD_PLAN.md). Ignored for legacy graphs.
    parser.add_argument('--ast_hidden_dim', type=int, default=cfg.AST_HIDDEN_DIM,
                        help='Hidden width of ast nodes, narrower than the others because there are so many')
    parser.add_argument(
        '--relation_aggr', type=str, default=','.join(f'{k}={v}' for k, v in cfg.RELATION_AGGR.items()),
        help='SAGE aggregation per relation, e.g. in_method=max (others use --sage_aggr)',
    )
    parser.add_argument('--max_batch_nodes', type=int, default=cfg.MAX_BATCH_NODES,
                        help='A batch closes before it would pass this many nodes')
    parser.add_argument('--token_vocab_size', type=int, default=cfg.TOKEN_VOCAB_SIZE,
                        help='Most common training-split sub-tokens kept in the vocabulary')
    parser.add_argument('--token_k', type=str, default='auto',
                        help="Sub-tokens kept per node: 'auto' (training split 99th percentile) or method=K,ast=K")
    parser.add_argument('--token_dim', type=int, default=cfg.TOKEN_DIM, help='Width of the sub-token bag')
    parser.add_argument('--kind_dim', type=int, default=cfg.KIND_DIM, help='Width of the ast kind embedding')
    parser.add_argument('--ast_pool', choices=['mean', 'max', 'both'], default='both',
                        help='Pool ast nodes by mean, max or both in the per-type readout')

    # Training hyperparameters
    parser.add_argument('--lr', type=float, default=cfg.LR)
    parser.add_argument('--batch_size', type=int, default=cfg.BATCH_SIZE)
    parser.add_argument(
        '--num_workers',
        type=int,
        default=_default_num_workers(),
        help='PyTorch DataLoader workers (default: min(16, cpu_count/2))',
    )
    parser.add_argument(
        '--prefetch_factor',
        type=int,
        default=4,
        help='Batches prefetched per worker when num_workers > 0 (default: 4)',
    )
    parser.add_argument(
        '--no_persistent_workers',
        action='store_true',
        help='Disable persistent DataLoader workers',
    )
    parser.add_argument(
        '--no_pin_memory',
        action='store_true',
        help='Disable pin_memory even when CUDA is used',
    )
    parser.add_argument('--weight_decay', type=float, default=cfg.WEIGHT_DECAY)
    parser.add_argument('--epochs', type=int, default=cfg.EPOCHS)
    parser.add_argument('--patience', type=int, default=cfg.PATIENCE)
    parser.add_argument(
        '--no_early_stopping',
        action='store_true',
        default=True,
        help='Disable early stopping and always train for all --epochs (default)',
    )
    parser.add_argument(
        '--early_stopping',
        action='store_false',
        dest='no_early_stopping',
        help='Enable early stopping using --patience',
    )

    # Loss options
    parser.add_argument('--use_focal_loss', action='store_true', default=None)
    parser.add_argument('--focal_gamma', type=float, default=cfg.FOCAL_GAMMA)
    parser.add_argument('--class_weight', action='store_true', default=None)
    parser.add_argument(
        '--decision_threshold',
        type=float,
        default=None,
        help='Manually set decision threshold for buggy class (overrides target_precision)'
    )
    parser.add_argument(
        '--target_precision',
        type=float,
        default=None,
        help='Select threshold on val set to reach this precision (max recall)'
    )
    parser.add_argument(
        '--loss_type',
        type=str,
        default=None,
        choices=['focal', 'focal_loss', 'ce', 'cross_entropy', 'cross-entropy', 'class_weight'],
        help=(
            'Backward-compat alias for loss selection. '
            'Use "focal"/"focal_loss", "class_weight", or "ce"/"cross_entropy". '
            'When set, this overrides --use_focal_loss/--class_weight.'
        ),
    )

    # Study options (docs/studies/EMPIRICAL_STUDY_DESIGN.md)
    parser.add_argument(
        '--seed', type=int, default=None,
        help='Run once with this seed, instead of the model_config seed loop.',
    )
    parser.add_argument(
        '--normalize', type=str, default='none', choices=['none', 'train'],
        help='train: z-score the numeric node features with statistics from the training split only.',
    )
    parser.add_argument(
        '--standardize_code_text', action='store_true',
        help="Z-score each embedding column of the code's text too (file diffs, method diffs, extra code nodes), "
             'with statistics from the training split. Needs --normalize train. Without it those columns are so '
             'small beside the other inputs that the model does not use them.',
    )
    parser.add_argument(
        '--drop_groups', type=str, default='',
        help='Comma-separated feature groups to remove (see feature_groups.py), e.g. author_history,size',
    )
    parser.add_argument(
        '--keep_groups', type=str, default='',
        help='Comma-separated feature groups to keep; every other group is removed.',
    )
    parser.add_argument(
        '--feature_spec', type=str, default=None,
        help='A feature spec (TOML): the inputs each node type keeps, by name. The others are zeroed after '
             'normalisation, like a dropped group (feature_groups.read_feature_spec).',
    )

    return parser


def resolve_loss_args(args) -> None:
    """Check the threshold options and settle which loss the flags ask for, in place."""
    if args.decision_threshold is not None:
        if not (0.0 <= args.decision_threshold <= 1.0):
            raise ValueError("--decision_threshold must be between 0 and 1")

    if args.target_precision is not None:
        if not (0.0 < args.target_precision <= 1.0):
            raise ValueError("--target_precision must be in (0, 1]")

    # Backward compatibility for older CLI usage.
    if args.loss_type:
        lt = args.loss_type.lower()
        if lt in ('focal', 'focal_loss'):
            args.use_focal_loss = True
            args.class_weight = False
        elif lt == 'class_weight':
            args.use_focal_loss = False
            args.class_weight = True
        else:
            # ce / cross_entropy / cross-entropy
            args.use_focal_loss = False
            if args.class_weight:
                logger.warning(
                    "Ignoring --class_weight because --loss_type=%s implies "
                    "standard cross-entropy.",
                    args.loss_type,
                )
                args.class_weight = False
    else:
        # Apply config defaults only when flags not explicitly set
        if args.use_focal_loss is None and args.class_weight is None:
            if cfg.USE_FOCAL_LOSS:
                args.use_focal_loss = True
                args.class_weight = False
            elif cfg.CLASS_WEIGHT:
                args.use_focal_loss = False
                args.class_weight = True
            else:
                args.use_focal_loss = False
                args.class_weight = False
        else:
            # Normalize unset flags
            if args.use_focal_loss is None:
                args.use_focal_loss = False
            if args.class_weight is None:
                args.class_weight = False
    

if __name__ == '__main__':
    args = make_parser().parse_args()
    resolve_loss_args(args)

    logger.info("Loading dataset once for this run...")
    preloaded_dataset = load_source_dataset(args)

    # Multi-seed evaluation support
    if args.seed is not None:
        main(args, seed=args.seed, dataset=preloaded_dataset)
    elif cfg.NUM_SEEDS > 1:
        logger.info(f"\n{'='*80}")
        logger.info(
            "Running multi-seed evaluation with %s different seeds",
            cfg.NUM_SEEDS,
        )
        logger.info(f"{'='*80}\n")
        
        all_results = []
        for seed_idx in range(cfg.NUM_SEEDS):
            current_seed = cfg.SEED + seed_idx
            logger.info(f"\n{'='*80}")
            logger.info(
                f"SEED {seed_idx + 1}/{cfg.NUM_SEEDS}: {current_seed}"
            )
            logger.info(f"{'='*80}\n")

            test_metrics = main(args, seed=current_seed, dataset=preloaded_dataset)
            all_results.append(test_metrics)
        
        # Aggregate results across seeds
        logger.info(f"\n{'='*80}")
        logger.info(
            "MULTI-SEED EVALUATION RESULTS (%s seeds)",
            cfg.NUM_SEEDS,
        )
        logger.info(f"{'='*80}\n")
        
        # Calculate mean and std for each metric
        metrics_keys = all_results[0].keys()
        aggregated = {}
        
        for key in metrics_keys:
            values = [result[key] for result in all_results]
            mean_val = np.mean(values)
            std_val = np.std(values)
            aggregated[key] = {'mean': mean_val, 'std': std_val}
            logger.info(f"{key:20s}: {mean_val:.4f} ± {std_val:.4f}")
        
        logger.info(f"\nAll runs:")
        for i, result in enumerate(all_results):
            logger.info(
                "Seed %s: %s",
                cfg.SEED - cfg.NUM_SEEDS + i + 1,
                result,
            )
            
    else:
        # Single seed run
        main(args, dataset=preloaded_dataset)
