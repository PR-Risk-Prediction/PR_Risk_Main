"""
Training utilities for heterogeneous GNN models.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

import numpy as np
from numpy import trapezoid
import torch
import torch.nn.functional as F
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    roc_auc_score,
    confusion_matrix,
    classification_report,
    precision_recall_curve,
)
from torch_geometric.loader import DataLoader
from tqdm import tqdm

logger = logging.getLogger(__name__)


def train_epoch(
    model: torch.nn.Module,
    loader: DataLoader,
    optimizer: torch.optim.Optimizer,
    criterion: torch.nn.Module,
    device: torch.device,
) -> Tuple[float, float]:
    """Train for one epoch."""
    model.train()
    total_loss = 0
    all_preds = []
    all_labels = []

    for batch in tqdm(loader, desc="Training", leave=False):
        batch = batch.to(device)

        if not hasattr(batch, "y") or batch.y is None:
            logger.warning("Skipping batch with missing labels")
            continue

        target = batch.y.view(-1)
        if target.numel() == 0:
            logger.warning("Skipping batch with empty labels")
            continue

        optimizer.zero_grad()

        logits = model(batch)

        if logits.dim() == 1:
            logits = logits.unsqueeze(0)

        if logits.size(0) != target.size(0):
            logger.warning(
                "Size mismatch: logits %s, target %s", logits.size(0), target.size(0)
            )
            min_n = min(logits.size(0), target.size(0))
            logits = logits[:min_n]
            target = target[:min_n]

        loss = criterion(logits, target)

        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
        optimizer.step()

        total_loss += loss.item()

        preds = torch.argmax(logits, dim=1)
        all_preds.extend(preds.cpu().numpy())
        all_labels.extend(target.cpu().numpy())

    avg_loss = total_loss / len(loader)
    accuracy = accuracy_score(all_labels, all_preds)

    return avg_loss, accuracy


@torch.no_grad()
def evaluate(
    model: torch.nn.Module,
    loader: DataLoader,
    criterion: torch.nn.Module,
    device: torch.device,
    return_details: bool = False,
    threshold: float | None = None,
) -> Dict[str, Any]:
    """Evaluate model."""
    model.eval()
    total_loss = 0
    all_preds = []
    all_labels = []
    all_probs = []

    for batch in tqdm(loader, desc="Evaluating", leave=False):
        batch = batch.to(device)

        if not hasattr(batch, "y") or batch.y is None:
            logger.warning("Skipping batch with missing labels")
            continue

        target = batch.y.view(-1)
        if target.numel() == 0:
            logger.warning("Skipping batch with empty labels")
            continue

        logits = model(batch)

        if logits.dim() == 1:
            logits = logits.unsqueeze(0)

        if logits.size(0) != target.size(0):
            logger.warning(
                "Size mismatch: logits %s, target %s", logits.size(0), target.size(0)
            )
            min_n = min(logits.size(0), target.size(0))
            logits = logits[:min_n]
            target = target[:min_n]

        loss = criterion(logits, target)
        total_loss += loss.item()

        probs = F.softmax(logits, dim=1)
        if threshold is None:
            preds = torch.argmax(logits, dim=1)
        else:
            preds = (probs[:, 1] >= threshold).long()

        all_preds.extend(preds.cpu().numpy())
        all_labels.extend(target.cpu().numpy())
        all_probs.extend(probs[:, 1].cpu().numpy())

    unique_labels = np.unique(all_labels)

    pr_auc = 0.0
    if len(unique_labels) > 1:
        precision_vals, recall_vals, _ = precision_recall_curve(
            all_labels, all_probs, pos_label=1
        )
        pr_auc = trapezoid(recall_vals,precision_vals)

    metrics = {
        "loss": total_loss / len(loader),
        "accuracy": accuracy_score(all_labels, all_preds),
        "precision": precision_score(
            all_labels, all_preds, pos_label=1, zero_division=0
        ),
        "recall": recall_score(all_labels, all_preds, pos_label=1, zero_division=0),
        "f1": f1_score(all_labels, all_preds, pos_label=1, zero_division=0),
        "auc": roc_auc_score(all_labels, all_probs) if len(unique_labels) > 1 else 0.0,
        "pr_auc": pr_auc,
    }

    if return_details:
        labels_np = np.array(all_labels)
        preds_np = np.array(all_preds)
        probs_np = np.array(all_probs)
        metrics.update(
            {
                "labels": labels_np,
                "preds": preds_np,
                "probs": probs_np,
                "confusion_matrix": confusion_matrix(labels_np, preds_np, labels=[0, 1]),
                "classification_report": classification_report(
                    labels_np,
                    preds_np,
                    labels=[0, 1],
                    target_names=["non-buggy", "buggy"],
                    zero_division=0,
                    output_dict=True,
                ),
            }
        )

    return metrics

