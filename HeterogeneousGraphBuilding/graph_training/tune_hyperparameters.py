"""
Professional Hyperparameter Tuning for Heterogeneous GNN
Uses Optuna for Bayesian optimization to find the best hyperparameters.

Setup 1: Custom Repos (Explicit Split)
In this setup, you tune the model by training on one set of repositories and validating on a different set. This is useful for checking how well the model generalizes to unseen projects (Cross-Project).

Train: Uses graphs from repo_A
Validate: Uses graphs from repo_B (Optimization metric is calculated here)
Test: Uses graphs from repo_C (Passed to the final "best command" script for future evaluation)

python3 tune_hyperparameters.py \
    --train_dir "../graphs/repo_A" \
    --val_dir "../graphs/repo_B" \
    --test_dir "../graphs/repo_C" \
    --n_trials 50

Note: You can also combine multiple repos for training by separating them with commas: 
--train_dir "../graphs/repo_A,../graphs/repo_D"

For Example for setup 2 Train on Kafka, Flink, Hadoop, Hbase, Beam, Validate on Camel , Test on Hibernate, Wildfly

python3 HeterogeneousGraphBuilding/graph_training/tune_hyperparameters.py \
    --train_dir "graphs/apache_beam,graphs/apache_flink,graphs/apache_hadoop,graphs/apache_hbase,graphs/apache_kafka" \
    --val_dir "graphs/apache_camel" \
    --test_dir "graphs/hibernate_hibernate-orm,graphs/wildfly_wildfly" \
    --n_trials 64 \
    --max_epochs 100



Setup 2: All Repos (Stratified Split)
In this setup, you provide a list of repositories. The script loads all graphs from them, mixes them together, and performs a stratified random split (e.g., 70% Train, 15% Val) for tuning.

python3 HeterogeneousGraphBuilding/graph_training/tune_hyperparameters.py \
    --graph_dir "graphs/apache_beam,graphs/apache_camel,graphs/apache_flink,graphs/apache_hadoop,graphs/apache_hbase,graphs/apache_kafka,graphs/hibernate_hibernate-orm,graphs/wildfly_wildfly" \
    --n_trials 64 \
    --max_epochs 100

After the tuning finishes, the script will generate a shell script (e.g., tuning_results/best_training_command_20260206.sh) containing the train_gnn.py command with the best hyperparameters found.

If you used Setup 1, this generated command will automatically include your --train_dir, --val_dir, and --test_dir arguments.
If you used Setup 2, it will include the --graph_dir argument.

"""

import os
import sys
import argparse
import logging
import json
from pathlib import Path
from datetime import datetime

import torch
import torch.nn as nn
import numpy as np
import optuna
from optuna.samplers import GridSampler
from torch_geometric.loader import DataLoader

# Import training functions from train_gnn
from data_utils import PRGraphDataset, time_based_split, load_db_name_map
from model_definition import HeteroGNN
from model_train import train_epoch, evaluate
from model_util import FocalLoss


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

#Paths
BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_GRAPH_DIR = BASE_DIR / "graphs" / "apache_kafka"
_DATA_CACHE = {}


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


def _dataset_cache_key(args):
    return (
        args.train_dir,
        args.val_dir,
        args.test_dir,
        args.graph_dir,
        args.train_ratio,
        args.val_ratio,
        args.test_ratio,
        args.split_strategy,
        args.db_name_map,
        args.seed,
        args.use_mongo,
        args.mongo_uri,
        args.db_name,
        args.collection_name,
    )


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
        all_graphs.extend(temp_dataset.graphs)
        if dataset_ref is None:
            dataset_ref = temp_dataset
            
    if dataset_ref:
        dataset_ref.graphs = all_graphs
        return dataset_ref
    return None

def _graph_feature_dims(graph):
    """
    Get feature dimensions for each node type in a graph.
    
    Args:
        graph: HeteroData graph
    
    Returns:
        dict: {node_type: feature_dim}
    """
    dims = {}
    for nt in graph.node_types:
        x = graph[nt].x
        d = x.shape[0] if x.dim() == 1 else x.shape[1]
        dims[nt] = d
    return dims

def filter_graphs_by_dims(graphs, ref_dims):
    """
    Filter graphs to keep only those matching the reference feature dimensions.
    
    Args:
        graphs: List of HeteroData graphs
        ref_dims: dict of {node_type: feature_dim} to match
    
    Returns:
        list: Filtered graphs matching ref_dims
    """
    kept = []
    dropped = 0
    for g in graphs:
        if _graph_feature_dims(g) == ref_dims:
            kept.append(g)
        else:
            dropped += 1
    if dropped:
        logger.warning(f"Dropped {dropped} graphs due to feature-dim mismatch.")
    return kept


def load_datasets_cached(args):
    """
    Load datasets once and reuse across Optuna trials to avoid repeated I/O.
    """
    key = _dataset_cache_key(args)
    cached = _DATA_CACHE.get(key)
    if cached is not None:
        logger.info("Using cached datasets (skipping reload).")
        return cached

    if args.split_strategy != "time":
        logger.warning(
            "--split_strategy=%s was provided, but this script now enforces "
            "time-based split in all modes.",
            args.split_strategy,
        )

    if args.train_dir or args.val_dir or args.test_dir:
        source_dirs = [d for d in [args.train_dir, args.val_dir, args.test_dir] if d]
        merged_dirs = ",".join(source_dirs)
        logger.info("Using TIME-BASED split strategy (Custom source directories)")
        logger.info(f"Loading source graphs from: {merged_dirs}")
        dataset = load_dataset_from_dirs(merged_dirs, args)
    else:
        logger.info("Using TIME-BASED split strategy (All Repos)")
        logger.info(f"Loading dataset from {args.graph_dir}...")
        dataset = load_dataset_from_dirs(args.graph_dir, args)

    if getattr(dataset, "graph_version", None) is not None:
        raise ValueError(
            "tune_hyperparameters.py supports legacy graphs only. It would tune a model that ignores the "
            "method and ast nodes of these version 6 graphs. Train them with train_gnn.py."
        )

    db_name_map = load_db_name_map(args.db_name_map)
    train_dataset, val_dataset, _ = time_based_split(
        dataset,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        test_ratio=args.test_ratio,
        mongo_uri=args.mongo_uri,
        db_name=args.db_name,
        use_mongo_fallback=True,
        db_name_map=db_name_map,
    )

    # Filter graphs to ensure consistent feature dimensions
    if len(train_dataset) == 0 or len(val_dataset) == 0:
        raise ValueError("Empty train/val dataset. Please check your graph directories.")

    ref_dims = _graph_feature_dims(train_dataset[0])
    logger.info(f"Reference feature dimensions: {ref_dims}")

    original_train_count = len(train_dataset)
    original_val_count = len(val_dataset)

    train_dataset = filter_graphs_by_dims(train_dataset, ref_dims)
    val_dataset = filter_graphs_by_dims(val_dataset, ref_dims)

    logger.info(f"Train: kept {len(train_dataset)}/{original_train_count} graphs")
    logger.info(f"Val: kept {len(val_dataset)}/{original_val_count} graphs")

    if len(train_dataset) == 0 or len(val_dataset) == 0:
        raise ValueError(
            "No graphs remaining after filtering. "
            "Please rebuild all graphs with consistent embeddings."
        )

    # Get node feature dimensions from first (filtered) graph
    sample_graph = train_dataset[0]
    node_feature_dims = {}
    for node_type in ['pr', 'commit', 'file', 'author']:
        if node_type in sample_graph.node_types:
            x = sample_graph[node_type].x
            node_feature_dims[node_type] = x.shape[0] if x.dim() == 1 else x.shape[1]

    # Precompute label counts for weighting
    train_labels = [g.y.item() for g in train_dataset]
    label_counts = {0: train_labels.count(0), 1: train_labels.count(1)}

    cached = {
        "train_dataset": train_dataset,
        "val_dataset": val_dataset,
        "node_feature_dims": node_feature_dims,
        "label_counts": label_counts,
    }
    _DATA_CACHE[key] = cached
    return cached

def objective(trial, args):
    """
    Objective function for Optuna hyperparameter optimization.
    
    Args:
        trial: Optuna trial object
        args: Command-line arguments
    
    Returns:
        Best validation F1 score
    """
    
    # ============================================================================
    # SUGGEST HYPERPARAMETERS FROM GRID
    # ============================================================================

    hidden_dim   = trial.suggest_categorical("hidden_dim", [128, 256])
    num_layers   = trial.suggest_int("num_layers", 2, 6)
    dropout      = trial.suggest_float("dropout", 0.1, 0.5)
    lr           = trial.suggest_float("lr", 1e-4, 1e-2, log=True)
    weight_decay = trial.suggest_float("weight_decay", 1e-5, 1e-3, log=True)
    batch_size   = trial.suggest_categorical("batch_size", [16, 32, 64])

    conv_type = trial.suggest_categorical("conv_type", ["sage", "gat"])
    sage_aggr = "mean"
    if conv_type == "sage":
        sage_aggr = trial.suggest_categorical("sage_aggr", ["mean", "max"])

    use_focal_loss = trial.suggest_categorical("use_focal_loss", [True, False])
    if use_focal_loss:
        focal_gamma = trial.suggest_categorical("focal_gamma", [1.0, 2.0, 3.0])
        use_class_weight = False
    else:
        use_class_weight = True
        focal_gamma = None

    
    logger.info(f"\n{'='*80}")
    logger.info(f"Trial {trial.number}: Testing hyperparameters:")
    logger.info(f"  hidden_dim={hidden_dim}, num_layers={num_layers}, dropout={dropout}")
    if conv_type == "sage":
        logger.info(f"  conv_type={conv_type} (aggr={sage_aggr}), lr={lr:.6f}, batch_size={batch_size}")
    else:
        logger.info(f"  conv_type={conv_type}, lr={lr:.6f}, batch_size={batch_size}")
    # logger.info(f"  weight_decay={weight_decay:.6f}, use_focal_loss={use_focal_loss}")
    # if use_focal_loss:
    #     logger.info(f"  focal_gamma={focal_gamma}")
    # else:
    #     logger.info(f"  use_class_weight={use_class_weight}")
    logger.info(f"{'='*80}\n")
    
    # ============================================================================
    # LOAD DATASET
    # ============================================================================

    # Per-trial seeding for reproducibility
    seed = args.seed + trial.number
    torch.manual_seed(seed)
    np.random.seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed(seed)

    device = torch.device('cuda' if torch.cuda.is_available() and not args.no_cuda else 'cpu')

    cached = load_datasets_cached(args)
    train_dataset = cached["train_dataset"]
    val_dataset = cached["val_dataset"]
    node_feature_dims = cached["node_feature_dims"]
    label_counts = cached["label_counts"]
    
    # Create dataloaders
    dl_kwargs = _loader_kwargs(args, device)
    if trial.number == 0:
        logger.info(
            "DataLoader settings: num_workers=%s, prefetch_factor=%s, pin_memory=%s, persistent_workers=%s",
            args.num_workers,
            args.prefetch_factor if args.num_workers > 0 else 0,
            bool(dl_kwargs.get('pin_memory', False)),
            bool(dl_kwargs.get('persistent_workers', False)),
        )
    train_loader = DataLoader(train_dataset, batch_size=batch_size, shuffle=True, **dl_kwargs)
    val_loader = DataLoader(val_dataset, batch_size=batch_size, shuffle=False, **dl_kwargs)
    
    # ============================================================================
    # CREATE MODEL
    # ============================================================================
    
    model = HeteroGNN(
        node_feature_dims=node_feature_dims,
        hidden_dim=hidden_dim,
        num_layers=num_layers,
        num_classes=2,
        dropout=dropout,
        conv_type=conv_type,
        sage_aggr=sage_aggr,
        # Fixed for the whole study, never tuned. The readout defines the arm,
        # so tuning it would mix architecture selection with hyperparameters
        # and neither result could be read.
        readout=getattr(args, "readout", "pr_only"),
    ).to(device)
    
    # ============================================================================
    # LOSS FUNCTION & OPTIMIZER
    # ============================================================================
    
    if use_focal_loss:
        # Calculate class weights for Focal Loss
        non_buggy_count = label_counts.get(0, 0)
        buggy_count = label_counts.get(1, 0)
        alpha = torch.tensor(
            [1.0, non_buggy_count / (buggy_count + 1e-6)],
            dtype=torch.float32,
            device=device,
        )
        criterion = FocalLoss(alpha=alpha, gamma=focal_gamma)
        logger.info(f"Using Focal Loss (gamma={focal_gamma}, alpha=[1.0, {alpha[1]:.3f}])")
    elif use_class_weight:
        # Calculate class weights
        non_buggy_count = label_counts.get(0, 0)
        buggy_count = label_counts.get(1, 0)
        weight = torch.tensor(
            [1.0, non_buggy_count / (buggy_count + 1e-6)],
            dtype=torch.float32,
            device=device,
        )
        criterion = nn.CrossEntropyLoss(weight=weight)
        logger.info(f"Using weighted Cross-Entropy (weight=[1.0, {weight[1]:.3f}])")
    else:
        criterion = nn.CrossEntropyLoss()
        logger.info("Using standard Cross-Entropy Loss")
    
    optimizer = torch.optim.Adam(
        model.parameters(),
        lr=lr,
        weight_decay=weight_decay
    )
    
    # ============================================================================
    # TRAINING LOOP
    # ============================================================================
    
    best_val_f1 = 0.0
    for epoch in range(1, args.max_epochs + 1):
        # Train
        train_loss, train_acc = train_epoch(
            model, train_loader, optimizer, criterion, device
        )
        
        # Validate
        val_metrics = evaluate(model, val_loader, criterion, device)
        val_f1 = val_metrics['f1']
        val_recall = val_metrics['recall']
        val_precision = val_metrics['precision']
        val_pr_auc = val_metrics['pr_auc']
        
        # Log progress
        if epoch % 5 == 0 or epoch == 1:
            logger.info(
                f"Epoch {epoch:3d}/{args.max_epochs}: "
                f"Train Loss={train_loss:.4f}, Train Acc={train_acc:.4f} | "
                f"Val PR-AUC={val_pr_auc:.4f}, Val F1={val_f1:.4f}, "
                f"Val Recall={val_recall:.4f}, Val Precision={val_precision:.4f}"
            )
        
        # Track best validation F1
        if val_f1 > best_val_f1:
            best_val_f1 = val_f1
        
    logger.info(f"Trial {trial.number} completed with best Val F1: {best_val_f1:.4f}\n")
    
    return best_val_f1


def main():
    parser = argparse.ArgumentParser(description='Hyperparameter Tuning for Heterogeneous GNN')
    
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
                       help='Explicit directory for test graphs (unused in tuning but kept for consistency)')
    
    # Split strategy
    # parser.add_argument('--stratified_split', action='store_true',
    #                    help='Use stratified random split instead of time-based split')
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
        choices=['stratified', 'time'],
        help='Split strategy for --graph_dir (default: time)'
    )
    
    # Tuning parameters
    parser.add_argument('--n_trials', type=int, default=324,
                       help='Number of hyperparameter combinations to try')
    parser.add_argument('--max_epochs', type=int, default=50,
                       help='Maximum epochs per trial (early stopping will reduce this)')
    parser.add_argument('--study_name', type=str, default='gnn_hyperparameter_tuning',
                       help='Name of the Optuna study')
    parser.add_argument('--storage', type=str, default=None,
                       help='Optuna storage URL (e.g., sqlite:///optuna_study.db)')
    
    # Other
    parser.add_argument('--seed', type=int, default=42,
                       help='Random seed')
    parser.add_argument('--no_cuda', action='store_true',
                       help='Disable CUDA')
    parser.add_argument('--output_dir', type=str, default='tuning_results',
                       help='Directory to save tuning results')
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
    
    args = parser.parse_args()
    
    # Create output directory
    os.makedirs(args.output_dir, exist_ok=True)
    
    # Set random seeds
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed(args.seed)
    
    # ============================================================================
    # CREATE OPTUNA STUDY
    # ============================================================================
    
    logger.info("\n" + "="*80)
    logger.info("STARTING HYPERPARAMETER TUNING WITH OPTUNA")
    logger.info("="*80)
    logger.info(f"Number of trials: {args.n_trials}")
    logger.info(f"Max epochs per trial: {args.max_epochs}")
    logger.info(f"Study name: {args.study_name}")
    if args.train_dir:
        logger.info("Split strategy: Explicit (Custom Repos)")
    else:
        if args.split_strategy == "time":
            logger.info("Split strategy: Time-Based")
        else:
            logger.info("Split strategy: Stratified")
    logger.info("="*80 + "\n")
    
    # Create study without pruning so every trial runs to completion
    study = optuna.create_study(
        study_name=args.study_name,
        direction='maximize',  # Maximize validation F1
        # sampler=GridSampler(GRID), # Removed to allow dynamic search space (TPE is default)
        storage=args.storage,
        load_if_exists=True
    )
    
    # Run optimization
    study.optimize(
        lambda trial: objective(trial, args),
        n_trials=args.n_trials,
        show_progress_bar=True
    )
    
    # ============================================================================
    # RESULTS
    # ============================================================================
    
    logger.info("\n" + "="*80)
    logger.info("HYPERPARAMETER TUNING COMPLETED")
    logger.info("="*80)
    logger.info(f"Number of finished trials: {len(study.trials)}")
    logger.info(f"Best trial: {study.best_trial.number}")
    logger.info(f"Best validation F1: {study.best_value:.4f}")
    logger.info("\nBest hyperparameters:")
    for key, value in study.best_params.items():
        logger.info(f"  {key}: {value}")
    logger.info("="*80 + "\n")
    
    # Save results
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    results_file = os.path.join(args.output_dir, f'best_hyperparameters_{timestamp}.json')
    
    results = {
        'best_trial': study.best_trial.number,
        'best_value': study.best_value,
        'best_params': study.best_params,
        'n_trials': len(study.trials),
        'study_name': args.study_name,
        'timestamp': timestamp
    }
    
    with open(results_file, 'w') as f:
        json.dump(results, f, indent=2)
    
    logger.info(f"Best hyperparameters saved to: {results_file}")
    
    # Generate training command with best parameters
    best_conv_type = study.best_params.get('conv_type', 'sage')
    best_sage_aggr = study.best_params.get('sage_aggr', 'mean')
    cmd_parts = [
        "python HeterogeneousGraphBuilding/graph_training/train_gnn.py",
        f"--hidden_dim {study.best_params['hidden_dim']}",
        f"--num_layers {study.best_params['num_layers']}",
        f"--dropout {study.best_params['dropout']}",
        f"--conv_type {best_conv_type}",
        f"--lr {study.best_params['lr']:.6f}",
        f"--batch_size {study.best_params['batch_size']}",
        f"--weight_decay {study.best_params['weight_decay']:.6f}",
    ]
    if best_conv_type == "sage":
        cmd_parts.append(f"--sage_aggr {best_sage_aggr}")
    
    if args.train_dir:
        cmd_parts.append(f"--train_dir '{args.train_dir}'")
        cmd_parts.append(f"--val_dir '{args.val_dir}'")
        if args.test_dir:
             cmd_parts.append(f"--test_dir '{args.test_dir}'")
    else:
        cmd_parts.append(f"--graph_dir '{args.graph_dir}'")
    
    # if args.stratified_split:
    #     cmd_parts.append("--stratified_split")
    
    if study.best_params.get('use_focal_loss', False):
        cmd_parts.append("--use_focal_loss")
        cmd_parts.append(f"--focal_gamma {study.best_params['focal_gamma']}")
    else:
        # In this tuning setup, non-focal implies class-weighted CE.
        cmd_parts.append("--class_weight")
    
    if not args.train_dir:
        cmd_parts.append(f"--split_strategy {args.split_strategy}")
        cmd_parts.append(f"--train_ratio {args.train_ratio}")
        cmd_parts.append(f"--val_ratio {args.val_ratio}")
        cmd_parts.append(f"--test_ratio {args.test_ratio}")
        if args.db_name_map:
            cmd_parts.append(f"--db_name_map '{args.db_name_map}'")
    cmd_parts.append(f"--num_workers {args.num_workers}")
    cmd_parts.append(f"--prefetch_factor {args.prefetch_factor}")
    if args.no_persistent_workers:
        cmd_parts.append("--no_persistent_workers")
    if args.no_pin_memory:
        cmd_parts.append("--no_pin_memory")

    cmd_parts.append("--epochs 100")
    cmd_parts.append("--patience 15")
    
    training_command = " \\\n    ".join(cmd_parts)
    
    # Save training command
    cmd_file = os.path.join(args.output_dir, f'best_training_command_{timestamp}.sh')
    with open(cmd_file, 'w') as f:
        f.write("#!/bin/bash\n\n")
        f.write("# Best hyperparameters found by Optuna\n")
        f.write(f"# Validation F1: {study.best_value:.4f}\n")
        f.write(f"# Trial: {study.best_trial.number}\n")
        f.write(f"# Date: {timestamp}\n\n")
        f.write(training_command + "\n")
    
    os.chmod(cmd_file, 0o755)  # Make executable
    
    logger.info(f"\nTraining command saved to: {cmd_file}")
    logger.info("\nRun the best model with:")
    logger.info(f"  bash {cmd_file}")
    logger.info("\nOr copy this command:")
    logger.info(f"\n{training_command}\n")
    
    # Save all trials to CSV
    trials_df = study.trials_dataframe()
    trials_csv = os.path.join(args.output_dir, f'all_trials_{timestamp}.csv')
    trials_df.to_csv(trials_csv, index=False)
    logger.info(f"All trials saved to: {trials_csv}")
    
    # Optionally create visualization
    try:
        import plotly
        
        # Optimization history
        fig = optuna.visualization.plot_optimization_history(study)
        fig.write_html(os.path.join(args.output_dir, f'optimization_history_{timestamp}.html'))
        
        # Parameter importances
        fig = optuna.visualization.plot_param_importances(study)
        fig.write_html(os.path.join(args.output_dir, f'param_importances_{timestamp}.html'))
        
        # Parallel coordinate plot
        fig = optuna.visualization.plot_parallel_coordinate(study)
        fig.write_html(os.path.join(args.output_dir, f'parallel_coordinate_{timestamp}.html'))
        
        logger.info(f"Visualizations saved to: {args.output_dir}/")
    except ImportError:
        logger.warning("Plotly not installed. Skipping visualizations. Install with: pip install plotly")


if __name__ == '__main__':
    main()
