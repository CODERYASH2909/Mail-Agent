"""PyTorch network for the local triage classifier."""
from __future__ import annotations

import io
from dataclasses import asdict, dataclass

import torch
from torch import nn

from app.ml.features import LABELS, NUM_BUCKETS


@dataclass
class ModelConfig:
    num_buckets: int = NUM_BUCKETS
    embed_dim: int = 32
    hidden: int = 64
    num_classes: int = len(LABELS)
    dropout: float = 0.3


class TriageNet(nn.Module):
    """EmbeddingBag(mean) -> Linear -> ReLU -> Dropout -> Linear.

    ``EmbeddingBag`` consumes a flat tensor of token ids plus per-example offsets, so variable
    length e-mails need no padding.
    """

    def __init__(self, cfg: ModelConfig | None = None) -> None:
        super().__init__()
        self.cfg = cfg or ModelConfig()
        self.embedding = nn.EmbeddingBag(self.cfg.num_buckets, self.cfg.embed_dim, mode="mean")
        self.head = nn.Sequential(
            nn.Linear(self.cfg.embed_dim, self.cfg.hidden),
            nn.ReLU(),
            nn.Dropout(self.cfg.dropout),
            nn.Linear(self.cfg.hidden, self.cfg.num_classes),
        )

    def forward(self, ids: torch.Tensor, offsets: torch.Tensor) -> torch.Tensor:
        return self.head(self.embedding(ids, offsets))


def save_checkpoint(model: TriageNet, extra: dict) -> bytes:
    """Serialise weights + config with ``torch.save`` (tensors and primitives only)."""
    buf = io.BytesIO()
    torch.save({"state_dict": model.state_dict(), "config": asdict(model.cfg), "extra": extra}, buf)
    return buf.getvalue()


def load_checkpoint(blob: bytes) -> tuple[TriageNet, dict]:
    """Load a checkpoint with ``weights_only=True`` so no arbitrary pickled code can execute."""
    data = torch.load(io.BytesIO(blob), map_location="cpu", weights_only=True)
    model = TriageNet(ModelConfig(**data["config"]))
    model.load_state_dict(data["state_dict"])
    model.eval()
    return model, data.get("extra", {})
