"""
Data loading and splitting utilities for heterogeneous GNN training.
"""

from __future__ import annotations

import logging
import pickle
import json
import os
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Tuple

import numpy as np
import pymongo
import torch
from torch_geometric.data import HeteroData
from tqdm import tqdm
from sklearn.model_selection import train_test_split

from code_graph_data import (
    BuildIdentity,
    CODE_GRAPH_VERSION,
    build_info_of,
    check_one_build,
    code_graph_to_hetero_data,
    is_code_graph,
)

logger = logging.getLogger(__name__)
_PR_CREATED_AT_CACHE: Dict[tuple, Dict[int, Any]] = {}


class PRGraphDataset:
    """
    Dataset for loading PR heterogeneous graphs from pickle files or MongoDB.
    """

    def __init__(
        self,
        graph_dir: str | None = None,
        mongo_uri: str = "mongodb://localhost:27017/",
        db_name: str = "prism_kafka_test",
        collection_name: str = "Hetero_Graphs_apache_kafka",
        use_mongo: bool = False,
    ):
        """
        Initialize dataset.

        Args:
            graph_dir: Directory containing .pkl graph files
            mongo_uri: MongoDB connection URI
            db_name: MongoDB database name
            collection_name: MongoDB collection name
            use_mongo: If True, load from MongoDB; else from pickle files
        """
        self.use_mongo = use_mongo
        self.graphs: List[HeteroData] = []
        # Set once, below, if every loaded graph is a version 6 one of a single build.
        self.graph_version: str | None = None
        self.build_info: Dict[str, Any] | None = None

        if use_mongo:
            logger.info("Loading graphs from MongoDB: %s.%s", db_name, collection_name)
            client = pymongo.MongoClient(mongo_uri)
            db = client[db_name]
            collection = db[collection_name]

            cursor = collection.find({})
            skipped_count = 0
            for doc in tqdm(cursor, desc="Loading graphs from MongoDB"):
                if doc.get("graph_version") == CODE_GRAPH_VERSION and "pickle_path" in doc:
                    raise ValueError(
                        f"{db_name}.{collection_name} holds version 6 index rows, not graphs "
                        "(build_all_graphs.py --code-nodes keeps graphs only as pickles). "
                        "Train with --graph_dir instead of --use_mongo."
                    )
                graph_dict = self._mongo_doc_to_dict(doc)
                hetero_data = self._dict_to_hetero_data(graph_dict)

                if hetero_data is None:
                    skipped_count += 1
                    continue

                self.graphs.append(hetero_data)

            logger.info("Loaded %s graphs from MongoDB", len(self.graphs))
            if skipped_count > 0:
                logger.warning("Skipped %s graphs with invalid/empty features", skipped_count)

        else:
            logger.info("Loading graphs from pickle files: %s", graph_dir)
            if graph_dir is None:
                raise ValueError("graph_dir must be provided when use_mongo is False")
            graph_dir_path = Path(graph_dir)
            pkl_files = sorted(graph_dir_path.glob("PR_*.pkl"))

            skipped_count = 0
            saw_legacy = False
            code_identities: Dict[str, BuildIdentity] = {}
            first_code_build: Dict[str, Any] | None = None
            for pkl_file in tqdm(pkl_files, desc="Loading graphs from pickle"):
                with open(pkl_file, "rb") as f:
                    graph_dict = pickle.load(f)
                if is_code_graph(graph_dict):
                    code_identities[str(pkl_file)] = BuildIdentity.of(graph_dict)
                    if first_code_build is None:
                        first_code_build = build_info_of(graph_dict)
                else:
                    saw_legacy = True
                hetero_data = self._dict_to_hetero_data(graph_dict)
                if hetero_data is None:
                    skipped_count += 1
                    continue
                self.graphs.append(hetero_data)

            if code_identities and saw_legacy:
                raise ValueError(
                    f"{graph_dir_path} mixes legacy and version 6 graphs. Point --graph_dir at a "
                    "folder of only one version."
                )
            if code_identities:
                check_one_build(code_identities)   # raises if the folder mixes builds
                self.graph_version = CODE_GRAPH_VERSION
                self.build_info = first_code_build

            logger.info("Loaded %s graphs from pickle files", len(self.graphs))
            if skipped_count > 0:
                logger.warning(
                    "Skipped %s graphs with invalid/empty features", skipped_count
                )

    def _mongo_doc_to_dict(self, doc: Dict) -> Dict:
        """Convert MongoDB document back to graph dict."""
        graph_dict: Dict = {}

        edge_key_mapping = {
            "file_modified_by_commit": ("file", "modified_by", "commit"),
            "commit_rev_modified_by_file": ("commit", "rev_modified_by", "file"),
            "commit_belongs_to_pr": ("commit", "belongs_to", "pr"),
            "pr_rev_belongs_to_commit": ("pr", "rev_belongs_to", "commit"),
            "author_authored_commit": ("author", "authored", "commit"),
            "commit_rev_authored_author": ("commit", "rev_authored", "author"),
            "author_created_pr": ("author", "created", "pr"),
            "pr_rev_created_author": ("pr", "rev_created", "author"),
            "file_relates_to_file": ("file", "relates_to", "file"),
            "pr_similar_to_pr": ("pr", "similar_to", "pr"),
        }

        for key, value in doc.items():
            if key == "_id":
                continue
            if isinstance(value, dict) and "x" in value:
                graph_dict[key] = {}
                for sub_key, sub_value in value.items():
                    if sub_key == "x":
                        graph_dict[key]["x"] = np.array(sub_value, dtype=np.float32)
                    else:
                        graph_dict[key][sub_key] = sub_value
            elif isinstance(value, dict) and "edge_index" in value:
                edge_tuple = edge_key_mapping.get(key, key)
                graph_dict[edge_tuple] = {
                    "edge_index": np.array(value["edge_index"], dtype=np.int64)
                }
            else:
                graph_dict[key] = value

        return graph_dict

    def _dict_to_hetero_data(self, graph_dict: Dict) -> HeteroData | None:
        """
        Convert graph dictionary to PyTorch Geometric HeteroData.

        Returns None if graph has empty/invalid features.
        """
        if is_code_graph(graph_dict):
            return code_graph_to_hetero_data(graph_dict)

        data = HeteroData()

        data.pr_number = graph_dict.get("pr_number")
        data.repo_owner = graph_dict.get("repo_owner")
        data.repo_name = graph_dict.get("repo_name")
        if "pr_created_at" in graph_dict:
            data.pr_created_at = graph_dict.get("pr_created_at")

        if "file" in graph_dict:
            num_file_nodes = graph_dict["file"].get("num_nodes", 0)
            file_features = graph_dict["file"].get("x", [])
            if num_file_nodes == 0 or len(file_features) == 0:
                return None

        for node_type in ["pr", "commit", "file", "author"]:
            if node_type in graph_dict:
                x = graph_dict[node_type]["x"]
                if isinstance(x, np.ndarray):
                    x_tensor = torch.tensor(x, dtype=torch.float)
                else:
                    x_array = np.array(x)
                    if x_array.size == 0:
                        return None
                    x_tensor = torch.tensor(x_array, dtype=torch.float)

                if x_tensor.numel() == 0:
                    return None

                if x_tensor.dim() == 1:
                    x_tensor = x_tensor.unsqueeze(0)

                data[node_type].x = x_tensor

        # Mark main PR node (index 0) so training can predict for target PR only.
        if "pr" in data.node_types and data["pr"].x.size(0) > 0:
            is_main = torch.zeros(data["pr"].x.size(0), dtype=torch.bool)
            is_main[0] = True
            data["pr"].is_main = is_main

        edge_types = [
            ("file", "modified_by", "commit"),
            ("commit", "rev_modified_by", "file"),
            ("commit", "belongs_to", "pr"),
            ("pr", "rev_belongs_to", "commit"),
            ("author", "authored", "commit"),
            ("commit", "rev_authored", "author"),
            ("author", "created", "pr"),
            ("pr", "rev_created", "author"),
            ("file", "relates_to", "file"),
            ("pr", "similar_to", "pr"),
        ]

        for edge_type in edge_types:
            if edge_type in graph_dict:
                edge_index = graph_dict[edge_type]["edge_index"]
                if isinstance(edge_index, np.ndarray):
                    data[edge_type].edge_index = torch.tensor(edge_index, dtype=torch.long)
                else:
                    data[edge_type].edge_index = torch.tensor(
                        np.array(edge_index), dtype=torch.long
                    )

        # Add reverse edges if missing (for backward compatibility)
        reverse_pairs = [
            (("file", "modified_by", "commit"), ("commit", "rev_modified_by", "file")),
            (("commit", "belongs_to", "pr"), ("pr", "rev_belongs_to", "commit")),
            (("author", "authored", "commit"), ("commit", "rev_authored", "author")),
            (("author", "created", "pr"), ("pr", "rev_created", "author")),
        ]

        for forward_type, reverse_type in reverse_pairs:
            if reverse_type in data.edge_index_dict:
                continue
            if forward_type not in data.edge_index_dict:
                continue
            edge_tensor = data[forward_type].edge_index
            if edge_tensor is None or edge_tensor.numel() == 0:
                continue
            reverse_edge_index = torch.stack([edge_tensor[1], edge_tensor[0]], dim=0)
            data[reverse_type].edge_index = reverse_edge_index

        label = graph_dict.get("label", 0)
        data.y = torch.tensor([label], dtype=torch.long)

        return data

    def __len__(self) -> int:
        return len(self.graphs)

    def __getitem__(self, idx: int) -> HeteroData:
        return self.graphs[idx]

    def get_label_distribution(self) -> Dict[int, int]:
        """Get distribution of labels."""
        labels = [graph.y.item() for graph in self.graphs if graph is not None]
        if not labels:
            return {}
        unique, counts = np.unique(labels, return_counts=True)
        return dict(zip(unique.tolist(), counts.tolist()))


def stratified_split(
    dataset: PRGraphDataset,
    train_ratio: float = 0.7,
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    seed: int = 42,
) -> Tuple[List[HeteroData], List[HeteroData], List[HeteroData]]:
    """
    Stratified random split - maintains class balance across all splits.
    """
    labels = np.array([g.y.item() for g in dataset.graphs if g is not None])
    if labels.size == 0:
        raise ValueError("No valid graphs available for stratified split")
    indices = np.arange(len(dataset.graphs))

    train_idx, temp_idx = train_test_split(
        indices,
        test_size=(val_ratio + test_ratio),
        stratify=labels,
        random_state=seed,
    )

    temp_labels = labels[temp_idx]
    val_size = val_ratio / (val_ratio + test_ratio)
    val_idx, test_idx = train_test_split(
        temp_idx,
        test_size=(1 - val_size),
        stratify=temp_labels,
        random_state=seed,
    )

    train_data = [dataset.graphs[i] for i in train_idx]
    val_data = [dataset.graphs[i] for i in val_idx]
    test_data = [dataset.graphs[i] for i in test_idx]

    logger.info(
        "Stratified split: Train=%s, Val=%s, Test=%s",
        len(train_data),
        len(val_data),
        len(test_data),
    )

    for split_name, split_data in [
        ("Train", train_data),
        ("Val", val_data),
        ("Test", test_data),
    ]:
        labels_split = [g.y.item() for g in split_data]
        unique, counts = np.unique(labels_split, return_counts=True)
        dist = dict(zip(unique.tolist(), counts.tolist()))
        buggy_ratio = dist.get(1, 0) / len(split_data) * 100
        logger.info(
            "%s - Buggy: %s, Non-buggy: %s (%.1f%% buggy)",
            split_name,
            dist.get(1, 0),
            dist.get(0, 0),
            buggy_ratio,
        )

    return train_data, val_data, test_data


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        # Handle common ISO formats (including trailing Z)
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _normalize_pr_number(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_db_name_map(value: str | None) -> Dict[str, str] | None:
    """
    Load DB name mapping from a JSON string or JSON file path.

    Expected keys can be:
      - "owner/repo"
      - "owner_repo"
      - "repo" (repo_name only)
    """
    if not value:
        return None
    if os.path.isfile(value):
        with open(value, "r") as f:
            return json.load(f)
    return json.loads(value)


def _resolve_db_name(
    repo_owner: str | None,
    repo_name: str | None,
    default_db: str | None,
    db_name_map: Dict[str, str] | None,
) -> str | None:
    if not db_name_map:
        return default_db
    if repo_owner and repo_name:
        key1 = f"{repo_owner}/{repo_name}"
        key2 = f"{repo_owner}_{repo_name}"
        if key1 in db_name_map:
            return db_name_map[key1]
        if key2 in db_name_map:
            return db_name_map[key2]
    if repo_name and repo_name in db_name_map:
        return db_name_map[repo_name]
    return default_db


def _load_pr_created_map(
    mongo_uri: str,
    db_name: str,
    repo_owner: str,
    repo_name: str,
) -> Dict[int, Any]:
    key = (db_name, repo_owner, repo_name)
    cached = _PR_CREATED_AT_CACHE.get(key)
    if cached is not None:
        return cached

    client = pymongo.MongoClient(mongo_uri)
    db = client[db_name]
    collection = db[f"ML_Features_{repo_owner}_{repo_name}"]

    mapping: Dict[int, Any] = {}
    for doc in collection.find({}, {"pr_number": 1, "pr_created_at": 1, "createdAt": 1}):
        pr_num = _normalize_pr_number(doc.get("pr_number"))
        if pr_num is None:
            continue
        mapping[pr_num] = doc.get("pr_created_at") or doc.get("createdAt")

    client.close()
    _PR_CREATED_AT_CACHE[key] = mapping
    return mapping


def time_based_split(
    dataset: PRGraphDataset,
    train_ratio: float = 0.7,
    val_ratio: float = 0.15,
    test_ratio: float = 0.15,
    mongo_uri: str | None = None,
    db_name: str | None = None,
    use_mongo_fallback: bool = False,
    db_name_map: Dict[str, str] | None = None,
) -> Tuple[List[HeteroData], List[HeteroData], List[HeteroData]]:
    """
    Time-based split to reduce temporal leakage.
    Uses pr_created_at if available, otherwise falls back to pr_number
    (grouped by repo_owner/repo_name). When use_mongo_fallback=True and
    mongo_uri/db_name provided, it will look up pr_created_at from
    ML_Features_<owner>_<repo> by pr_number.
    """
    graphs = [g for g in dataset.graphs if g is not None]
    if not graphs:
        raise ValueError("No valid graphs available for time-based split")

    repo_maps: Dict[tuple, Dict[int, Any]] = {}

    def _get_mongo_created_at(g: HeteroData) -> Any | None:
        if not use_mongo_fallback or not mongo_uri:
            return None
        owner = getattr(g, "repo_owner", None)
        repo = getattr(g, "repo_name", None)
        pr_num = _normalize_pr_number(getattr(g, "pr_number", None))
        if not owner or not repo or pr_num is None:
            return None
        resolved_db = _resolve_db_name(owner, repo, db_name, db_name_map)
        if not resolved_db:
            return None
        key = (resolved_db, owner, repo)
        if key not in repo_maps:
            try:
                repo_maps[key] = _load_pr_created_map(
                    mongo_uri,
                    resolved_db,
                    owner,
                    repo,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to load pr_created_at from Mongo for %s/%s: %s",
                    owner,
                    repo,
                    exc,
                )
                repo_maps[key] = {}
        return repo_maps[key].get(pr_num)

    def sort_key(g: HeteroData):
        dt = _parse_datetime(getattr(g, "pr_created_at", None))
        if dt is None:
            dt = _parse_datetime(_get_mongo_created_at(g))
        if dt is not None:
            return (0, dt)
        # Fallback: repo + PR number (not strictly time across repos)
        return (
            1,
            getattr(g, "repo_owner", ""),
            getattr(g, "repo_name", ""),
            getattr(g, "pr_number", 0),
        )

    graphs_sorted = sorted(graphs, key=sort_key)
    n = len(graphs_sorted)
    train_end = int(n * train_ratio)
    val_end = train_end + int(n * val_ratio)

    train_data = graphs_sorted[:train_end]
    val_data = graphs_sorted[train_end:val_end]
    test_data = graphs_sorted[val_end:]

    logger.info(
        "Time-based split: Train=%s, Val=%s, Test=%s",
        len(train_data),
        len(val_data),
        len(test_data),
    )

    for split_name, split_data in [
        ("Train", train_data),
        ("Val", val_data),
        ("Test", test_data),
    ]:
        labels_split = [g.y.item() for g in split_data]
        unique, counts = np.unique(labels_split, return_counts=True)
        dist = dict(zip(unique.tolist(), counts.tolist()))
        buggy_ratio = dist.get(1, 0) / len(split_data) * 100
        logger.info(
            "%s - Buggy: %s, Non-buggy: %s (%.1f%% buggy)",
            split_name,
            dist.get(1, 0),
            dist.get(0, 0),
            buggy_ratio,
        )

    return train_data, val_data, test_data
