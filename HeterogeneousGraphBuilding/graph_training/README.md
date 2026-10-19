# `graph_training/` — the GNN

Trains a heterogeneous graph neural network to predict whether a pull request introduced a defect.
Binary classification, one graph per PR.

## Where it plugs in

```
graphs/{owner}_{repo}/PR_*.pkl  ─┐
                                 ├──►  train_gnn  ──►  checkpoints/{name}/best_model.pt
Hetero_Graphs_*  (--use_mongo)  ─┘                     curves, test_results.txt
                                                              │
                                                              ▼
                                                       RiskScoring/
```

## The model

`HeteroGNN` in `model_definition.py`, 152 lines and simpler than it looks.

1. **Per-node-type input projection.** Node types have different widths (781, 778, 778, 8), so each
   gets its own small MLP into `hidden_dim`, default 128.
2. **`num_layers` rounds of `HeteroConv`**, default 2. Each round holds one convolution per edge
   type, ten of them, applied in parallel and summed at each destination node. So one "layer" is
   already ten small networks.
3. **Readout.** Reads the **main PR node only**, selected by the `is_main` mask.
4. **Classifier.** An MLP down to 2 classes.

`conv_type` is `sage` or `gat`; `sage_aggr` is `mean`, `max` or `lstm`. Defaults are SAGE with mean.

### Layers are hops

A GNN layer is one round of message passing, so `num_layers = 2` means information travels at most
two edges. Files already sit two hops from the PR node. **Anything three hops away contributes
nothing at all** under the current root-only readout.

This matters for the planned AST work: method nodes would sit at hop 3 and syntax nodes deeper
still, so they would be invisible regardless of their features. The fix is a readout change, not more
layers, and it is set out in `docs/design/EXTENDING_THE_GNN.md` section 5.5.

## Files

| File | Purpose |
|---|---|
| `train_gnn.py` | Main CLI. Loading, caching, splits, training loop, thresholds, checkpoints, plots |
| `model_definition.py` | `HeteroGNN` |
| `model_train.py` | `train_epoch` and `evaluate`, with sklearn metrics |
| `model_util.py` | `FocalLoss` and a checkpoint loader with a PyTorch 2.6 `weights_only` fallback |
| `model_config.py` | Defaults: hidden 128, 2 layers, dropout 0.3, lr 2e-4, batch 16, focal gamma 2, seed 42 |
| `data_utils.py` | `PRGraphDataset`, the dict-to-`HeteroData` conversion, and the split functions |
| `tune_hyperparameters.py` | Optuna search, emits the best training command |

## Splits

Three strategies. **Time-based is the default and the right one**, because a random split lets the
model learn from PRs merged after the ones it is tested on.

| Strategy | Behaviour |
|---|---|
| `time` | Order by `pr_created_at`, train on the past. Falls back to a Mongo lookup keyed by `db_name.json` when the field is missing |
| `stratified` | Random, class-balanced. Leaks time |
| `pr_csv` | Fixed per-repo `train`/`val`/`test` CSVs. The recovered `experimental_data_V2/` splits use this layout |

## Running

```powershell
# from pickles, time split
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --graph_dir "graphs/apache_kafka" --epochs 100 --batch_size 16 `
  --split_strategy time --checkpoint_dir checkpoints/kafka_time

# straight from MongoDB
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --use_mongo --db_name prrisk_kafka --collection_name Hetero_Graphs_apache_kafka --epochs 20

# cross-project: train on some repos, test on unseen ones
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --train_dir "graphs/apache_beam,graphs/apache_flink,graphs/apache_hadoop,graphs/apache_hbase,graphs/apache_kafka" `
  --val_dir "graphs/apache_camel" `
  --test_dir "graphs/hibernate_hibernate-orm,graphs/wildfly_wildfly" --epochs 100
```

Cross-project is the harder and more informative setting, and the one where the graph model showed
its clearest advantage in the previous work.

| Flag group | Flags |
|---|---|
| Source | `--graph_dir`, `--use_mongo`, `--db_name`, `--collection_name`, `--db_name_map` |
| Splits | `--split_strategy`, `--train_dir`, `--val_dir`, `--test_dir`, `--train_ratio` and siblings |
| Model | `--hidden_dim`, `--num_layers`, `--dropout`, `--conv_type`, `--sage_aggr` |
| Optimiser | `--lr`, `--batch_size`, `--weight_decay`, `--epochs`, `--patience` |
| Loss | `--use_focal_loss`, `--focal_gamma`, `--class_weight`, `--loss_type` |
| Threshold | `--decision_threshold`, `--target_precision` |
| Caching | `--dataset_cache_file`, `--refresh_dataset_cache` |

`--target_precision` picks a threshold on validation data that reaches a given precision while
maximising recall. Useful when a tool that flags too much gets ignored.

Early stopping is **off** by default. Pass `--early_stopping` to enable it with `--patience`.

## Tuning

```powershell
python HeterogeneousGraphBuilding\graph_training\tune_hyperparameters.py `
  --graph_dir "graphs/apache_kafka" --n_trials 20 --max_epochs 30 `
  --output_dir tuning_results --storage sqlite:///optuna_kafka.db
```

Passing `--storage` lets an interrupted study resume. Output includes the best parameters and a
ready-to-run training command.

## Gotcha that matters most

**`data_utils.py::_dict_to_hetero_data` copies only `x` and `edge_index`.**

The graph dict on disk carries `file.filenames`, `file.patch`, `pr.pr_numbers` and
`author.identifiers`. **All of them are dropped at load time.** The object the model sees cannot turn
file node 7 into a path.

That is fine for training, where only tensors matter. It is blocking for explanation, because a mask
returns node indices and nothing can name them. It is about a three-line fix and it is the first item
in the explanation work. See `docs/design/EXPLAINABILITY.md` section 10.

The loader also returns `None`, dropping the graph, when the file node count is zero or any node
type's features are empty.
