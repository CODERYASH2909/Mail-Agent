"""Training pipeline for the local triage model.

Pipeline: examples -> stratified train/validation split -> ``Dataset`` + ``DataLoader`` (custom collate)
-> class-weighted cross-entropy -> AdamW -> backpropagation loop with early stopping ->
validation metrics -> precision-driven choice of the auto-skip confidence threshold.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass, field
from typing import Optional, Sequence

import torch
from torch import nn
from torch.utils.data import DataLoader, Dataset

from app.ml.features import LABEL_TO_ID, LABELS, token_ids
from app.ml.model import ModelConfig, TriageNet, save_checkpoint

MIN_EXAMPLES = 150
TARGET_SKIP_PRECISION = 0.97
MIN_VAL_SKIPS = 10


class TrainingError(Exception):
    """The data is not sufficient for training (message is shown to the user)."""


@dataclass
class Example:
    feature_text: str
    label: str


class EmailDataset(Dataset):
    def __init__(self, examples: Sequence[Example]) -> None:
        self.items = [(token_ids(e.feature_text), LABEL_TO_ID[e.label]) for e in examples]

    def __len__(self) -> int:
        return len(self.items)

    def __getitem__(self, idx: int) -> tuple[list[int], int]:
        return self.items[idx]


def collate(batch: list[tuple[list[int], int]]) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Flatten variable-length id lists into (ids, offsets, labels) for ``nn.EmbeddingBag``."""
    ids: list[int] = []
    offsets: list[int] = []
    labels: list[int] = []
    for tokens, label in batch:
        offsets.append(len(ids))
        ids.extend(tokens)
        labels.append(label)
    return (torch.tensor(ids, dtype=torch.long), torch.tensor(offsets, dtype=torch.long),
            torch.tensor(labels, dtype=torch.long))


def stratified_split(examples: Sequence[Example], val_fraction: float, seed: int) -> tuple[list[Example], list[Example]]:
    rng = random.Random(seed)
    by_label: dict[str, list[Example]] = {}
    for e in examples:
        by_label.setdefault(e.label, []).append(e)
    train: list[Example] = []
    val: list[Example] = []
    for items in by_label.values():
        rng.shuffle(items)
        n_val = max(1, round(len(items) * val_fraction)) if len(items) > 1 else 0
        val.extend(items[:n_val])
        train.extend(items[n_val:])
    rng.shuffle(train)
    rng.shuffle(val)
    return train, val


@dataclass
class TrainResult:
    checkpoint: bytes
    n_train: int
    n_val: int
    metrics: dict
    auto_skip_safe: bool
    skip_threshold: float
    history: list[dict] = field(default_factory=list)


@torch.no_grad()
def predict_probs(model: TriageNet, loader: DataLoader) -> tuple[torch.Tensor, torch.Tensor]:
    model.eval()
    all_probs, all_labels = [], []
    for ids, offsets, labels in loader:
        all_probs.append(torch.softmax(model(ids, offsets), dim=1))
        all_labels.append(labels)
    return torch.cat(all_probs), torch.cat(all_labels)


def _choose_skip_threshold(probs: torch.Tensor, labels: torch.Tensor) -> tuple[bool, float, dict]:
    """Smallest confidence for which 'skip' predictions on held-out data reach the target precision."""
    skip_id = LABEL_TO_ID["skip"]
    skip_prob = probs[:, skip_id]
    pred_skip = probs.argmax(dim=1) == skip_id
    n_val_skips = int((labels == skip_id).sum())
    info = {"val_skips": n_val_skips}
    if n_val_skips < MIN_VAL_SKIPS:
        info["reason"] = f"fewer than {MIN_VAL_SKIPS} skip examples in the validation set"
        return False, 1.0, info
    for thr in (0.80, 0.85, 0.90, 0.93, 0.95, 0.97, 0.98, 0.99):
        chosen = pred_skip & (skip_prob >= thr)
        n = int(chosen.sum())
        if n < MIN_VAL_SKIPS // 2:
            continue
        precision = float((labels[chosen] == skip_id).float().mean())
        if precision >= TARGET_SKIP_PRECISION:
            info.update(threshold=thr, precision_at_threshold=precision, recall_at_threshold=n / n_val_skips)
            return True, thr, info
    info["reason"] = f"no confidence threshold reached {TARGET_SKIP_PRECISION:.0%} skip precision"
    return False, 1.0, info


def train_triage(examples: Sequence[Example], *, epochs: int = 40, batch_size: int = 32, lr: float = 3e-3,
                 patience: int = 6, seed: int = 7, min_examples: int = MIN_EXAMPLES,
                 cfg: Optional[ModelConfig] = None) -> TrainResult:
    present = {e.label for e in examples}
    if len(examples) < min_examples:
        raise TrainingError(f"Need at least {min_examples} analysed e-mails to train; found {len(examples)}.")
    if len(present) < 2 or "skip" not in present:
        raise TrainingError("The training data needs both 'skip' and at least one other category.")

    torch.manual_seed(seed)
    train_ex, val_ex = stratified_split(examples, 0.2, seed)
    train_loader = DataLoader(EmailDataset(train_ex), batch_size=batch_size, shuffle=True, collate_fn=collate)
    val_loader = DataLoader(EmailDataset(val_ex), batch_size=128, shuffle=False, collate_fn=collate)

    counts = torch.zeros(len(LABELS))
    for e in train_ex:
        counts[LABEL_TO_ID[e.label]] += 1
    weights = counts.sum() / (len(LABELS) * counts.clamp(min=1))  # inverse-frequency class weights
    criterion = nn.CrossEntropyLoss(weight=weights)

    model = TriageNet(cfg)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)

    best_state, best_val, stale = copy.deepcopy(model.state_dict()), float("inf"), 0
    history: list[dict] = []
    for epoch in range(1, epochs + 1):
        model.train()
        total, seen = 0.0, 0
        for ids, offsets, labels in train_loader:
            optimizer.zero_grad()
            loss = criterion(model(ids, offsets), labels)
            loss.backward()  # backpropagation
            nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            optimizer.step()
            total += loss.item() * len(labels)
            seen += len(labels)
        model.eval()
        with torch.no_grad():
            val_loss, val_seen = 0.0, 0
            for ids, offsets, labels in val_loader:
                val_loss += criterion(model(ids, offsets), labels).item() * len(labels)
                val_seen += len(labels)
        val_loss /= max(1, val_seen)
        history.append({"epoch": epoch, "train_loss": round(total / max(1, seen), 4), "val_loss": round(val_loss, 4)})
        if val_loss < best_val - 1e-4:
            best_val, best_state, stale = val_loss, copy.deepcopy(model.state_dict()), 0
        else:
            stale += 1
            if stale >= patience:
                break
    model.load_state_dict(best_state)

    probs, labels = predict_probs(model, val_loader)
    preds = probs.argmax(dim=1)
    metrics: dict = {"accuracy": round(float((preds == labels).float().mean()), 4), "epochs_run": len(history),
                     "best_val_loss": round(best_val, 4), "per_class": {}}
    for name, idx in LABEL_TO_ID.items():
        tp = int(((preds == idx) & (labels == idx)).sum())
        fp = int(((preds == idx) & (labels != idx)).sum())
        fn = int(((preds != idx) & (labels == idx)).sum())
        metrics["per_class"][name] = {
            "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "recall": round(tp / (tp + fn), 4) if tp + fn else None,
            "support": int((labels == idx).sum()),
        }
    safe, threshold, info = _choose_skip_threshold(probs, labels)
    metrics["auto_skip"] = info

    blob = save_checkpoint(model, {"metrics": metrics, "skip_threshold": threshold, "auto_skip_safe": safe})
    return TrainResult(blob, len(train_ex), len(val_ex), metrics, safe, threshold, history)
