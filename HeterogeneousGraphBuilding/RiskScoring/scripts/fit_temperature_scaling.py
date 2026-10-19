"""
Fit temperature scaling on the validation split and export calibrated probabilities.

Run with:
    python HeterogeneousGraphBuilding\\RiskScoring\\scripts\\fit_temperature_scaling.py

The fixed defaults mirror the split used by the current saved checkpoints:
all graph pickle folders under ./graphs, time-based 70/15/15 split, and
db_name.json for per-repository MongoDB lookup fallback.
"""

from __future__ import annotations

import csv
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Iterable, List, Sequence

import numpy as np
import torch
import torch.nn.functional as F
from torch_geometric.data import HeteroData
from torch_geometric.loader import DataLoader


PROJECT_ROOT = Path(__file__).resolve().parents[3]
HGB_ROOT = PROJECT_ROOT / "HeterogeneousGraphBuilding"
RISK_SCORING_DIR = HGB_ROOT / "RiskScoring"
GRAPH_TRAINING_DIR = HGB_ROOT / "graph_training"
CALIBRATED_OUTPUT_DIR = RISK_SCORING_DIR / "outputs" / "calibrated_probabilities"

sys.path.insert(0, str(GRAPH_TRAINING_DIR))

from data_utils import PRGraphDataset, stratified_split, time_based_split  # noqa: E402
from model_definition import HeteroGNN  # noqa: E402
from model_util import load_checkpoint  # noqa: E402


LOGGER = logging.getLogger(__name__)

CHECKPOINT_PATH = PROJECT_ROOT / "checkpoints" / "checkpoints_s2" / "best_model.pt"
GRAPH_DIR = PROJECT_ROOT / "graphs"
VALIDATION_OUTPUT_CSV = CALIBRATED_OUTPUT_DIR / "validation.csv"
TEST_OUTPUT_CSV = CALIBRATED_OUTPUT_DIR / "test.csv"
SUMMARY_JSON = CALIBRATED_OUTPUT_DIR / "temperature_scaling_summary.json"

MONGO_URI = "mongodb://localhost:27017/"
DB_NAME = "prism_kafka_test"
DB_NAME_MAP = PROJECT_ROOT / "db_name.json"
COLLECTION_NAME = "Hetero_Graphs_apache_kafka"

SPLIT_STRATEGY = "time"
TRAIN_RATIO = 0.7
VAL_RATIO = 0.15
TEST_RATIO = 0.15
SEED = 42

HIDDEN_DIM = 128
NUM_LAYERS = 2
DROPOUT = 0.3
CONV_TYPE = "sage"
SAGE_AGGR = "mean"
# Must match the readout the checkpoint was trained with, or the classifier
# input width will not match and load_state_dict will fail.
READOUT = "pr_only"

BATCH_SIZE = 16
NUM_WORKERS = 0
PREFETCH_FACTOR = 4
NO_PERSISTENT_WORKERS = False
NO_PIN_MEMORY = False
NO_CUDA = False


def resolve_graph_dirs(source: str) -> List[Path]:
    """Resolve a file/directory argument into directories containing PR_*.pkl."""
    if not source:
        raise ValueError("graph_dir cannot be empty")

    resolved: List[Path] = []
    for raw_part in source.split(","):
        part = raw_part.strip()
        if not part:
            continue

        path = Path(part)
        if not path.is_absolute():
            path = (PROJECT_ROOT / path).resolve()

        if path.is_dir() and list(path.glob("PR_*.pkl")):
            resolved.append(path)
            continue

        if path.is_dir():
            for subdir in sorted([p for p in path.iterdir() if p.is_dir()]):
                if list(subdir.glob("PR_*.pkl")):
                    resolved.append(subdir)

    if not resolved:
        raise FileNotFoundError(f"No PR_*.pkl files found under: {source}")

    return resolved


def load_dataset_from_graph_dirs(args: SimpleNamespace) -> PRGraphDataset:
    """Load graph pickle files from one or more directories."""
    graph_dirs = resolve_graph_dirs(args.graph_dir)
    all_graphs: List[HeteroData] = []
    dataset_ref: PRGraphDataset | None = None

    for graph_dir in graph_dirs:
        LOGGER.info("Loading graphs from %s", graph_dir)
        dataset = PRGraphDataset(
            graph_dir=str(graph_dir),
            mongo_uri=args.mongo_uri,
            db_name=args.db_name,
            collection_name=args.collection_name,
            use_mongo=False,
        )
        all_graphs.extend(dataset.graphs)
        if dataset_ref is None:
            dataset_ref = dataset

    if dataset_ref is None:
        raise RuntimeError("No graph dataset could be loaded")

    dataset_ref.graphs = all_graphs
    LOGGER.info("Loaded %s graphs from %s graph directories", len(all_graphs), len(graph_dirs))
    return dataset_ref


def node_feature_dims(graph: HeteroData) -> dict[str, int]:
    """Infer node feature dimensions from a graph."""
    dims: dict[str, int] = {}
    for node_type in ["pr", "commit", "file", "author"]:
        if node_type not in graph.node_types:
            continue
        x = graph[node_type].x
        dims[node_type] = int(x.shape[0] if x.dim() == 1 else x.shape[1])
    return dims


def filter_consistent_graphs(dataset: PRGraphDataset) -> dict[str, int]:
    """Remove graphs whose node feature dimensions do not match the first graph."""
    if len(dataset) == 0:
        raise ValueError("Dataset is empty")

    expected = node_feature_dims(dataset[0])
    valid_graphs: List[HeteroData] = []
    skipped = 0

    for graph in dataset.graphs:
        current = node_feature_dims(graph)
        if current == expected:
            valid_graphs.append(graph)
        else:
            skipped += 1

    if skipped:
        LOGGER.warning("Skipped %s graphs with inconsistent feature dimensions", skipped)

    dataset.graphs = valid_graphs
    LOGGER.info("Node feature dimensions: %s", expected)
    return expected


def split_dataset(
    dataset: PRGraphDataset,
    args: SimpleNamespace,
) -> tuple[Sequence[HeteroData], Sequence[HeteroData], Sequence[HeteroData]]:
    """Create train/validation/test splits."""
    if args.split_strategy == "stratified":
        return stratified_split(
            dataset,
            train_ratio=args.train_ratio,
            val_ratio=args.val_ratio,
            test_ratio=args.test_ratio,
            seed=args.seed,
        )

    db_name_map = None
    if args.db_name_map:
        db_name_map_path = Path(args.db_name_map)
        if not db_name_map_path.is_absolute():
            db_name_map_path = (PROJECT_ROOT / db_name_map_path).resolve()
        db_name_map = json.loads(db_name_map_path.read_text(encoding="utf-8"))

    return time_based_split(
        dataset,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        test_ratio=args.test_ratio,
        mongo_uri=args.mongo_uri,
        db_name=args.db_name,
        use_mongo_fallback=True,
        db_name_map=db_name_map,
    )


def build_loader(graphs: Sequence[HeteroData], args: SimpleNamespace) -> DataLoader:
    """Build a deterministic DataLoader."""
    kwargs = {"batch_size": args.batch_size, "shuffle": False}
    if args.num_workers > 0:
        kwargs["num_workers"] = args.num_workers
        kwargs["persistent_workers"] = not args.no_persistent_workers
        kwargs["prefetch_factor"] = args.prefetch_factor
    if torch.cuda.is_available() and not args.no_cuda and not args.no_pin_memory:
        kwargs["pin_memory"] = True
    return DataLoader(graphs, **kwargs)


@torch.no_grad()
def collect_logits_and_labels(
    model: torch.nn.Module,
    loader: DataLoader,
    device: torch.device,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Collect logits and labels from a split."""
    model.eval()
    logits_parts: List[torch.Tensor] = []
    label_parts: List[torch.Tensor] = []

    for batch in loader:
        batch = batch.to(device)
        target = batch.y.view(-1)
        logits = model(batch)
        if logits.dim() == 1:
            logits = logits.unsqueeze(0)

        if logits.size(0) != target.size(0):
            min_n = min(logits.size(0), target.size(0))
            logits = logits[:min_n]
            target = target[:min_n]

        logits_parts.append(logits.detach().cpu())
        label_parts.append(target.detach().cpu())

    if not logits_parts:
        raise ValueError("No logits collected")

    return torch.cat(logits_parts, dim=0), torch.cat(label_parts, dim=0)


def fit_temperature(validation_logits: torch.Tensor, validation_labels: torch.Tensor) -> float:
    """Fit scalar temperature by minimizing validation cross entropy."""
    logits = validation_logits.float()
    labels = validation_labels.long()
    log_temperature = torch.nn.Parameter(torch.zeros(1))
    optimizer = torch.optim.LBFGS(
        [log_temperature],
        lr=0.1,
        max_iter=100,
        line_search_fn="strong_wolfe",
    )

    def closure() -> torch.Tensor:
        optimizer.zero_grad()
        temperature = torch.exp(log_temperature).clamp(min=1e-6)
        loss = F.cross_entropy(logits / temperature, labels)
        loss.backward()
        return loss

    before = F.cross_entropy(logits, labels).item()
    optimizer.step(closure)
    temperature = float(torch.exp(log_temperature).detach().item())
    after = F.cross_entropy(logits / temperature, labels).item()

    LOGGER.info("Validation NLL before scaling: %.6f", before)
    LOGGER.info("Validation NLL after scaling:  %.6f", after)
    LOGGER.info("Fitted temperature: %.6f", temperature)
    return temperature


def graph_pr_numbers(graphs: Iterable[HeteroData]) -> List[int | str]:
    """Extract PR numbers in split order."""
    values: List[int | str] = []
    for idx, graph in enumerate(graphs):
        value = getattr(graph, "pr_number", None)
        if isinstance(value, torch.Tensor):
            value = value.item() if value.numel() == 1 else value.tolist()
        values.append(value if value is not None else idx)
    return values


def write_probability_csv(
    path: Path,
    graphs: Sequence[HeteroData],
    logits: torch.Tensor,
    labels: torch.Tensor,
    temperature: float,
) -> None:
    """Write raw and temperature-scaled positive-class probabilities."""
    raw_probs = F.softmax(logits.float(), dim=1)[:, 1].numpy()
    scaled_probs = F.softmax(logits.float() / temperature, dim=1)[:, 1].numpy()
    pr_numbers = graph_pr_numbers(graphs)

    if len(pr_numbers) != len(labels):
        raise ValueError(
            f"PR number count ({len(pr_numbers)}) does not match predictions ({len(labels)})"
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "pr_number",
                "true_label",
                "model_probability",
                "scaled_probability",
            ],
        )
        writer.writeheader()
        for pr_number, label, raw_prob, scaled_prob in zip(
            pr_numbers,
            labels.numpy(),
            raw_probs,
            scaled_probs,
        ):
            writer.writerow(
                {
                    "pr_number": pr_number,
                    "true_label": int(label),
                    "model_probability": f"{float(raw_prob):.10f}",
                    "scaled_probability": f"{float(scaled_prob):.10f}",
                }
            )


def write_summary_json(
    path: Path,
    args: SimpleNamespace,
    temperature: float,
    split_sizes: dict[str, int],
    validation_output_csv: Path,
    test_output_csv: Path,
) -> None:
    """Write a small reproducibility summary next to the CSV outputs."""
    summary = {
        "checkpoint": str(Path(args.checkpoint).resolve()),
        "graph_dir": args.graph_dir,
        "split_strategy": args.split_strategy,
        "train_ratio": args.train_ratio,
        "val_ratio": args.val_ratio,
        "test_ratio": args.test_ratio,
        "seed": args.seed,
        "temperature": temperature,
        "split_sizes": split_sizes,
        "validation_output_csv": str(validation_output_csv),
        "test_output_csv": str(test_output_csv),
    }
    path.write_text(json.dumps(summary, indent=2), encoding="utf-8")


def resolve_calibrated_output_path(value: str | Path) -> Path:
    """Resolve relative output paths inside the calibrated output folder."""
    path = Path(value)
    if path.is_absolute():
        return path
    return (CALIBRATED_OUTPUT_DIR / path).resolve()


def build_config() -> SimpleNamespace:
    """Build the fixed configuration used by the bare script command."""
    return SimpleNamespace(
        checkpoint=str(CHECKPOINT_PATH),
        graph_dir=str(GRAPH_DIR),
        validation_output_csv=VALIDATION_OUTPUT_CSV,
        test_output_csv=TEST_OUTPUT_CSV,
        summary_json=SUMMARY_JSON,
        mongo_uri=MONGO_URI,
        db_name=DB_NAME,
        db_name_map=str(DB_NAME_MAP),
        collection_name=COLLECTION_NAME,
        split_strategy=SPLIT_STRATEGY,
        train_ratio=TRAIN_RATIO,
        val_ratio=VAL_RATIO,
        test_ratio=TEST_RATIO,
        seed=SEED,
        hidden_dim=HIDDEN_DIM,
        num_layers=NUM_LAYERS,
        dropout=DROPOUT,
        conv_type=CONV_TYPE,
        sage_aggr=SAGE_AGGR,
        readout=READOUT,
        batch_size=BATCH_SIZE,
        num_workers=NUM_WORKERS,
        prefetch_factor=PREFETCH_FACTOR,
        no_persistent_workers=NO_PERSISTENT_WORKERS,
        no_pin_memory=NO_PIN_MEMORY,
        no_cuda=NO_CUDA,
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    if len(sys.argv) > 1:
        raise SystemExit(
            "This script uses fixed defaults. Run it without arguments:\n"
            "python HeterogeneousGraphBuilding\\RiskScoring\\scripts\\fit_temperature_scaling.py"
        )
    args = build_config()

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)

    device = torch.device("cuda" if torch.cuda.is_available() and not args.no_cuda else "cpu")
    LOGGER.info("Using device: %s", device)

    dataset = load_dataset_from_graph_dirs(args)
    dims = filter_consistent_graphs(dataset)
    train_data, val_data, test_data = split_dataset(dataset, args)
    LOGGER.info(
        "Split sizes: train=%s, val=%s, test=%s",
        len(train_data),
        len(val_data),
        len(test_data),
    )

    model = HeteroGNN(
        node_feature_dims=dims,
        hidden_dim=args.hidden_dim,
        num_layers=args.num_layers,
        num_classes=2,
        dropout=args.dropout,
        conv_type=args.conv_type,
        sage_aggr=args.sage_aggr,
        readout=args.readout,
    ).to(device)

    checkpoint = load_checkpoint(args.checkpoint, device)
    model.load_state_dict(checkpoint["model_state_dict"])
    LOGGER.info("Loaded checkpoint: %s", args.checkpoint)

    val_loader = build_loader(val_data, args)
    test_loader = build_loader(test_data, args)

    val_logits, val_labels = collect_logits_and_labels(model, val_loader, device)
    temperature = fit_temperature(val_logits, val_labels)

    validation_output_csv = resolve_calibrated_output_path(args.validation_output_csv)
    write_probability_csv(
        validation_output_csv,
        val_data,
        val_logits,
        val_labels,
        temperature,
    )
    LOGGER.info("Wrote validation probabilities: %s", validation_output_csv)

    test_logits, test_labels = collect_logits_and_labels(model, test_loader, device)
    test_output_csv = resolve_calibrated_output_path(args.test_output_csv)
    write_probability_csv(test_output_csv, test_data, test_logits, test_labels, temperature)
    LOGGER.info("Wrote test probabilities: %s", test_output_csv)

    summary_json = resolve_calibrated_output_path(args.summary_json)
    write_summary_json(
        summary_json,
        args,
        temperature,
        {
            "train": len(train_data),
            "validation": len(val_data),
            "test": len(test_data),
        },
        validation_output_csv,
        test_output_csv,
    )
    LOGGER.info("Wrote summary: %s", summary_json)


if __name__ == "__main__":
    main()
