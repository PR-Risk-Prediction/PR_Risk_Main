"""
Model utilities for heterogeneous GNN training.
"""

from __future__ import annotations

import argparse
import logging
from typing import Any, Dict

import torch
import torch.nn as nn
import torch.nn.functional as F

logger = logging.getLogger(__name__)


class FocalLoss(nn.Module):
    """
    Focal Loss for addressing class imbalance and preventing mode collapse.

    FL(p_t) = -alpha_t * (1 - p_t)^gamma * log(p_t)

    Args:
        alpha: Weighting factor (list of 2 values for binary classification)
        gamma: Focusing parameter (default=2.0)
        reduction: 'mean' or 'sum'
    """

    def __init__(self, alpha=None, gamma=2.0, reduction="mean"):
        super().__init__()
        self.alpha = alpha
        self.gamma = gamma
        self.reduction = reduction

    def forward(self, inputs: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
        ce_loss = F.cross_entropy(inputs, targets, reduction="none")
        p_t = torch.exp(-ce_loss)
        focal_loss = (1 - p_t) ** self.gamma * ce_loss

        if self.alpha is not None:
            alpha_t = self.alpha[targets]
            focal_loss = alpha_t * focal_loss

        if self.reduction == "mean":
            return focal_loss.mean()
        if self.reduction == "sum":
            return focal_loss.sum()
        return focal_loss


def load_checkpoint(path: str, device: torch.device) -> Dict[str, Any]:
    """
    Robust checkpoint loader for PyTorch 2.6+.
    Tries weights_only=True first, then allowlists argparse.Namespace,
    and finally falls back to weights_only=False if needed.
    """
    try:
        return torch.load(path, map_location=device, weights_only=True)
    except Exception as exc:
        logger.warning("weights_only=True failed for %s: %s", path, exc)
        if hasattr(torch.serialization, "safe_globals"):
            try:
                with torch.serialization.safe_globals([argparse.Namespace]):
                    return torch.load(path, map_location=device, weights_only=True)
            except Exception as exc2:
                logger.warning(
                    "weights_only=True with safe_globals failed for %s: %s", path, exc2
                )
        logger.warning(
            "Falling back to weights_only=False. Use only with trusted checkpoints."
        )
        return torch.load(path, map_location=device, weights_only=False)
