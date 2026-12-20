"""
Reload a trained GNN run, with exactly the inputs it was trained on.

A run folder holds best_model.pt, normalisation.json (fitted on the training split) and run.json (the
arguments, the feature groups that were removed and, for code-node runs, the model configuration), and
for code-node runs token_vocabulary.json. Graphs are normalised, given the run's token ids and masked the
same way before they are scored, and TrainedRun.check() confirms that the reloaded model reproduces the
test predictions it wrote.

Moved here from study/trained.py, which re-exports the names below, so that score_pr.py can use it
without importing study code.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import numpy as np
import torch
from torch_geometric.loader import DataLoader

from feature_groups import CODE_TEXT, apply_column_mask, apply_feature_mask, apply_normalisation
from graph_schema import numeric_widths
from model_definition import HeteroGNN
from model_util import load_checkpoint
from run_files import choose_threshold, prediction_keys, read_predictions, repo_label, spans_repos
from token_vocabulary import TokenVocabulary

VOCABULARY_FILE = "token_vocabulary.json"


def device_for(no_cuda: bool = False) -> torch.device:
    return torch.device("cuda" if torch.cuda.is_available() and not no_cuda else "cpu")


class TrainedRun:
    # What runs made before feature specs and extras have: nothing removed by name, the usual widths.
    removed_columns: Dict[str, List[int]] = {}
    widths: Optional[Dict[str, int]] = None

    def __init__(self, path: Path, device: torch.device):
        self.path = Path(path)
        record = json.loads((self.path / "run.json").read_text())
        self.record = record
        self.args = record["args"]
        self.seed = record["seed"]
        self.dropped = record.get("dropped_groups") or []
        # A run with a feature spec keeps the columns it removed, as indices per node type.
        self.removed_columns = (record.get("feature_spec") or {}).get("removed") or {}
        # Numeric columns per node type, when the run's build declared extras (graph_schema.extras).
        self.widths = numeric_widths(record.get("build_info")) if record.get("model_config") else None
        self.device = device
        # Runs on version 6 graphs record how their model was built. Earlier runs are rebuilt from
        # their arguments, exactly as before.
        self.model_config: Optional[dict] = record.get("model_config")
        if self.model_config:
            self.model = HeteroGNN.from_config(self.model_config).to(device)
        else:
            a = self.args
            self.model = HeteroGNN(
                node_feature_dims=record["node_feature_dims"], hidden_dim=a["hidden_dim"],
                num_layers=a["num_layers"], num_classes=2, dropout=a["dropout"],
                conv_type=a["conv_type"], sage_aggr=a["sage_aggr"], readout=a["readout"],
            ).to(device)
        state = load_checkpoint(str(self.path / "best_model.pt"), device)["model_state_dict"]
        self.model.load_state_dict(state)
        self.model.eval()
        self.stats = json.loads((self.path / "normalisation.json").read_text())
        vocabulary = self.path / VOCABULARY_FILE
        self.vocabulary: Optional[TokenVocabulary] = TokenVocabulary.load(vocabulary) if vocabulary.is_file() else None
        self.predictions = read_predictions(self.path / "predictions.csv")
        # PR numbers repeat across repositories, so a run over several keys its PRs by (repo, pr).
        self.multi_repo = spans_repos(self.predictions)
        val = self.predictions["val"]
        self.threshold = choose_threshold(val["label"], val["prob"])

    def prepare(self, graphs: List) -> None:
        """
        Normalise with this run's training statistics, give code nodes this run's token ids, and remove
        its dropped groups, in place. The order is the one training uses.
        """
        for g in graphs:
            apply_normalisation(g, self.stats)
            if self.vocabulary is not None:
                self.vocabulary.apply(g)
            if self.dropped:
                apply_feature_mask(g, self.dropped, self.widths)
            if self.removed_columns:
                apply_column_mask(g, self.removed_columns)

    def without_code_text(self, graphs: List) -> List:
        """
        Copies of prepared graphs with the code's text zeroed (feature_groups.CODE_TEXT): the embeddings of file
        diffs, method diffs and extra code nodes. Scoring them shows how much the model reads the code.
        """
        copies = [g.clone() for g in graphs]
        for g in copies:
            apply_feature_mask(g, [CODE_TEXT], self.widths)
        return copies

    @torch.no_grad()
    def score(self, graphs: List, batch_size: int = 64) -> np.ndarray:
        probs = []
        for batch in DataLoader(graphs, batch_size=batch_size, shuffle=False):
            batch = batch.to(self.device)
            probs.append(torch.softmax(self.model(batch), dim=1)[:, 1].cpu().numpy())
        return np.concatenate(probs) if probs else np.zeros(0)

    def key_of(self, graph) -> Union[int, Tuple[str, int]]:
        """How this run keys a graph (HeteroData) in check(): its PR number, or (repo, pr) over several repos."""
        pr = int(graph.pr_number)
        if not self.multi_repo:
            return pr
        return repo_label(getattr(graph, "repo_owner", None), getattr(graph, "repo_name", None)), pr

    def keys(self, split: str = "test") -> List[Union[int, Tuple[str, int]]]:
        """The keys of a split's stored predictions, in their order."""
        return prediction_keys(self.predictions[split], self.multi_repo)

    def check(self, graphs: Dict[object, object]) -> float:
        """
        Largest difference between re-scored and stored test probabilities. `graphs` maps each key that
        key_of gives to its graph.
        """
        test = self.predictions["test"]
        probs = self.score([graphs[k] for k in self.keys("test")])
        return float(np.max(np.abs(probs - test["prob"]))) if len(probs) else 0.0
