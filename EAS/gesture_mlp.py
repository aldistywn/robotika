"""MediaPipe landmark features and MLP gesture classifier."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
from torch import nn

from hands_labels import COMMAND_IDS, COMMAND_NAMES

FEATURE_DIM = 63
COMMAND_ORDER = tuple(COMMAND_NAMES)


def normalize_landmarks(landmarks: np.ndarray) -> np.ndarray:
    points = np.asarray(landmarks, dtype=np.float32)
    if points.ndim != 2 or points.shape[0] != 21 or points.shape[1] < 2:
        raise ValueError(f"Expected 21 landmarks, got {points.shape}")
    if points.shape[1] == 2:
        points = np.concatenate([points, np.zeros((21, 1), dtype=np.float32)], axis=1)
    points = points[:, :3].copy()
    wrist = points[0].copy()
    points -= wrist
    scale = float(np.linalg.norm(points[9]))
    if scale < 1e-6:
        scale = 1.0
    points /= scale
    return points.reshape(-1).astype(np.float32)


def landmarks_from_mediapipe(landmarks) -> np.ndarray:
    return np.asarray(
        [[float(item.x), float(item.y), float(item.z)] for item in landmarks],
        dtype=np.float32,
    )


def mirror_features(features: np.ndarray) -> np.ndarray:
    result = np.asarray(features, dtype=np.float32).copy()
    result[..., 0::3] *= -1.0
    return result


def mirror_command(command: str) -> str:
    if command == "2":
        return "3"
    if command == "3":
        return "2"
    return command


class GestureMLP(nn.Module):
    def __init__(
        self,
        hidden: tuple[int, int] = (128, 64),
        dropout: float = 0.2,
        num_classes: int = len(COMMAND_ORDER),
    ) -> None:
        super().__init__()
        first, second = hidden
        self.network = nn.Sequential(
            nn.Linear(FEATURE_DIM, first),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(first, second),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(second, num_classes),
        )

    def forward(self, inputs: torch.Tensor) -> torch.Tensor:
        return self.network(inputs)


def resolve_device(name: str = "auto") -> torch.device:
    if name != "auto":
        return torch.device(name)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def save_checkpoint(
    path: Path,
    model: GestureMLP,
    mean: torch.Tensor,
    std: torch.Tensor,
    metadata: dict,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "state_dict": model.state_dict(),
            "mean": mean.detach().cpu(),
            "std": std.detach().cpu(),
            "feature_dim": FEATURE_DIM,
            "command_order": COMMAND_ORDER,
            "command_ids": COMMAND_IDS,
            "metadata": metadata,
        },
        path,
    )


def load_checkpoint(
    path: Path,
    device: torch.device | str = "cpu",
) -> tuple[GestureMLP, torch.Tensor, torch.Tensor, dict]:
    target = torch.device(device)
    try:
        checkpoint = torch.load(path, map_location="cpu", weights_only=False)
    except TypeError:
        checkpoint = torch.load(path, map_location="cpu")
    metadata = checkpoint.get("metadata", {})
    hidden = tuple(metadata.get("hidden", (128, 64)))
    model = GestureMLP(hidden=hidden, dropout=float(metadata.get("dropout", 0.2)))
    model.load_state_dict(checkpoint["state_dict"])
    model.to(target)
    model.eval()
    mean = checkpoint["mean"].float().to(target)
    std = checkpoint["std"].float().to(target)
    return model, mean, std, checkpoint


def predict_features(
    model: GestureMLP,
    mean: torch.Tensor,
    std: torch.Tensor,
    features: np.ndarray,
    device: torch.device | str = "cpu",
) -> tuple[str, float, np.ndarray]:
    target = torch.device(device)
    tensor = torch.from_numpy(np.asarray(features, dtype=np.float32).reshape(1, -1)).to(target)
    tensor = (tensor - mean) / std
    with torch.no_grad():
        logits = model(tensor)
        probabilities = torch.softmax(logits, dim=1)[0].detach().cpu().numpy()
    index = int(np.argmax(probabilities))
    return COMMAND_ORDER[index], float(probabilities[index]), probabilities


def predict_landmarks(
    model: GestureMLP,
    mean: torch.Tensor,
    std: torch.Tensor,
    landmarks: np.ndarray,
    device: torch.device | str = "cpu",
) -> tuple[str, float, np.ndarray]:
    features = normalize_landmarks(landmarks)
    return predict_features(model, mean, std, features, device)
