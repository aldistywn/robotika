#!/usr/bin/env python3
"""Train the MediaPipe-landmark MLP gesture classifier."""

from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

from gesture_mlp import (
    COMMAND_ORDER,
    FEATURE_DIM,
    GestureMLP,
    mirror_features,
    resolve_device,
    save_checkpoint,
)
from hands_labels import COMMAND_IDS, COMMAND_NAMES

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "data" / "gesture"
MODEL_DIR = SCRIPT_DIR / "models"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train the HANDS gesture MLP.")
    parser.add_argument("--data", type=Path, default=DATA_DIR / "hands_landmarks.npz")
    parser.add_argument("--out", type=Path, default=MODEL_DIR / "gesture_mlp.pt")
    parser.add_argument("--metrics-out", type=Path, default=MODEL_DIR / "gesture_mlp.json")
    parser.add_argument("--val-subjects", default="Subject4")
    parser.add_argument("--test-subjects", default="Subject5")
    parser.add_argument("--epochs", type=int, default=150)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--dropout", type=float, default=0.2)
    parser.add_argument("--hidden", default="128,64")
    parser.add_argument("--patience", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="auto")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--no-mirror-augment", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args()


def parse_subjects(text: str) -> set[str]:
    return {item.strip() for item in text.split(",") if item.strip()}


def parse_hidden(text: str) -> tuple[int, int]:
    parts = [int(item.strip()) for item in text.split(",") if item.strip()]
    if len(parts) != 2:
        raise SystemExit("--hidden must contain two integers, for example 128,64")
    return parts[0], parts[1]


def stratified_indices(
    labels: np.ndarray,
    val_fraction: float,
    test_fraction: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    train_parts = []
    val_parts = []
    test_parts = []
    for label in np.unique(labels):
        indices = np.where(labels == label)[0]
        rng.shuffle(indices)
        total = len(indices)
        n_test = int(round(total * test_fraction))
        n_val = int(round(total * val_fraction))
        if total >= 3 and test_fraction > 0:
            n_test = max(1, n_test)
        if total >= 3 and val_fraction > 0:
            n_val = max(1, n_val)
        n_test = min(n_test, max(0, total - 1))
        n_val = min(n_val, max(0, total - n_test - 1))
        test_parts.append(indices[:n_test])
        val_parts.append(indices[n_test : n_test + n_val])
        train_parts.append(indices[n_test + n_val :])
    return (
        np.concatenate(train_parts) if train_parts else np.array([], dtype=int),
        np.concatenate(val_parts) if val_parts else np.array([], dtype=int),
        np.concatenate(test_parts) if test_parts else np.array([], dtype=int),
    )


def make_split(
    subjects: np.ndarray,
    labels: np.ndarray,
    val_subjects: set[str],
    test_subjects: set[str],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, str]:
    val_mask = np.isin(subjects, list(val_subjects)) if val_subjects else np.zeros(len(subjects), bool)
    test_mask = np.isin(subjects, list(test_subjects)) if test_subjects else np.zeros(len(subjects), bool)
    train_mask = ~(val_mask | test_mask)
    train_idx = np.where(train_mask)[0]
    val_idx = np.where(val_mask)[0]
    test_idx = np.where(test_mask)[0]
    mode = "subject"
    if len(train_idx) == 0:
        raise SystemExit("No training samples remain after subject split.")
    base = train_idx.copy()
    if len(val_idx) == 0 and len(test_idx) == 0:
        extra_train, extra_val, extra_test = stratified_indices(labels[base], 0.15, 0.15, rng)
        train_idx = base[extra_train]
        val_idx = base[extra_val]
        test_idx = base[extra_test]
        mode = "random"
    elif len(val_idx) == 0:
        extra_train, extra_val, _ = stratified_indices(labels[base], 0.15, 0.0, rng)
        train_idx = base[extra_train]
        val_idx = base[extra_val]
        mode = "subject_with_random_val"
    elif len(test_idx) == 0:
        extra_train, _, extra_test = stratified_indices(labels[base], 0.0, 0.15, rng)
        train_idx = base[extra_train]
        test_idx = base[extra_test]
        mode = "subject_with_random_test"
    return train_idx, val_idx, test_idx, mode


def evaluate(
    model: nn.Module,
    loader: DataLoader,
    criterion: nn.Module,
    device: torch.device,
) -> tuple[float, float, np.ndarray, np.ndarray]:
    model.eval()
    total_loss = 0.0
    total = 0
    predictions = []
    targets = []
    with torch.no_grad():
        for features, labels in loader:
            features = features.to(device)
            labels = labels.to(device)
            logits = model(features)
            loss = criterion(logits, labels)
            total_loss += float(loss.item()) * labels.numel()
            total += labels.numel()
            predictions.append(logits.argmax(dim=1).cpu().numpy())
            targets.append(labels.cpu().numpy())
    pred = np.concatenate(predictions) if predictions else np.array([], dtype=int)
    true = np.concatenate(targets) if targets else np.array([], dtype=int)
    accuracy = float((pred == true).mean()) if len(true) else 0.0
    return total_loss / max(1, total), accuracy, pred, true


def confusion_matrix(true: np.ndarray, pred: np.ndarray, classes: int) -> np.ndarray:
    matrix = np.zeros((classes, classes), dtype=np.int64)
    for actual, predicted in zip(true, pred):
        if 0 <= actual < classes and 0 <= predicted < classes:
            matrix[int(actual), int(predicted)] += 1
    return matrix


def classification_report(matrix: np.ndarray) -> dict[str, dict[str, float]]:
    report = {}
    for index, command in enumerate(COMMAND_ORDER):
        true_positive = float(matrix[index, index])
        false_positive = float(matrix[:, index].sum() - true_positive)
        false_negative = float(matrix[index, :].sum() - true_positive)
        precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
        recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        report[command] = {
            "name": COMMAND_NAMES[command],
            "support": int(matrix[index, :].sum()),
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
    return report


def main() -> int:
    args = parse_args()
    if not args.data.is_file():
        raise SystemExit(f"Landmark dataset not found: {args.data}")
    data = np.load(args.data, allow_pickle=False)
    features = data["X"].astype(np.float32)
    labels = data["y"].astype(np.int64)
    subjects = data["subject"].astype(str)
    if args.limit:
        features = features[: args.limit]
        labels = labels[: args.limit]
        subjects = subjects[: args.limit]
    if len(features) == 0:
        raise SystemExit("Landmark dataset is empty.")
    if features.shape[1] != FEATURE_DIM:
        raise SystemExit(f"Expected {FEATURE_DIM} features, got {features.shape[1]}.")
    if labels.min() < 0 or labels.max() >= len(COMMAND_ORDER):
        raise SystemExit("Labels must be in the range 0..4.")

    rng = np.random.default_rng(args.seed)
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)

    train_idx, val_idx, test_idx, split_mode = make_split(
        subjects,
        labels,
        parse_subjects(args.val_subjects),
        parse_subjects(args.test_subjects),
        rng,
    )
    if len(val_idx) == 0:
        raise SystemExit("Validation split is empty.")
    if len(test_idx) == 0:
        raise SystemExit("Test split is empty.")

    X_train, y_train = features[train_idx], labels[train_idx]
    X_val, y_val = features[val_idx], labels[val_idx]
    X_test, y_test = features[test_idx], labels[test_idx]

    if not args.no_mirror_augment:
        mirrored = mirror_features(X_train)
        mirrored_labels = y_train.copy()
        is_kiri = y_train == COMMAND_IDS["kiri"]
        is_kanan = y_train == COMMAND_IDS["kanan"]
        mirrored_labels[is_kiri] = COMMAND_IDS["kanan"]
        mirrored_labels[is_kanan] = COMMAND_IDS["kiri"]
        X_train = np.concatenate([X_train, mirrored], axis=0)
        y_train = np.concatenate([y_train, mirrored_labels], axis=0)

    mean = X_train.mean(axis=0, keepdims=True).astype(np.float32)
    std = X_train.std(axis=0, keepdims=True).astype(np.float32)
    std[std < 1e-6] = 1.0
    X_train = (X_train - mean) / std
    X_val = (X_val - mean) / std
    X_test = (X_test - mean) / std

    device = resolve_device(args.device)
    hidden = parse_hidden(args.hidden)
    model = GestureMLP(hidden=hidden, dropout=args.dropout).to(device)
    counts = np.bincount(y_train, minlength=len(COMMAND_ORDER)).astype(np.float32)
    weights = np.zeros_like(counts)
    present = counts > 0
    weights[present] = len(y_train) / (present.sum() * counts[present])
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(weights, device=device))

    train_loader = DataLoader(
        TensorDataset(
            torch.tensor(X_train, dtype=torch.float32),
            torch.tensor(y_train, dtype=torch.long),
        ),
        batch_size=args.batch_size,
        shuffle=True,
    )
    val_loader = DataLoader(
        TensorDataset(
            torch.tensor(X_val, dtype=torch.float32),
            torch.tensor(y_val, dtype=torch.long),
        ),
        batch_size=args.batch_size,
        shuffle=False,
    )
    test_loader = DataLoader(
        TensorDataset(
            torch.tensor(X_test, dtype=torch.float32),
            torch.tensor(y_test, dtype=torch.long),
        ),
        batch_size=args.batch_size,
        shuffle=False,
    )

    optimizer = torch.optim.AdamW(
        model.parameters(),
        lr=args.lr,
        weight_decay=args.weight_decay,
    )
    best_state = copy.deepcopy(model.state_dict())
    best_accuracy = -1.0
    best_epoch = 0
    stale = 0
    epochs_run = 0
    for epoch in range(1, args.epochs + 1):
        epochs_run = epoch
        model.train()
        for batch_features, batch_labels in train_loader:
            batch_features = batch_features.to(device)
            batch_labels = batch_labels.to(device)
            optimizer.zero_grad()
            logits = model(batch_features)
            loss = criterion(logits, batch_labels)
            loss.backward()
            optimizer.step()
        val_loss, val_accuracy, _, _ = evaluate(model, val_loader, criterion, device)
        if val_accuracy > best_accuracy + 1e-9:
            best_accuracy = val_accuracy
            best_epoch = epoch
            best_state = copy.deepcopy(model.state_dict())
            stale = 0
        else:
            stale += 1
        if not args.quiet and (epoch == 1 or epoch % 10 == 0):
            print(
                f"Epoch {epoch:03d}: val_loss={val_loss:.4f} "
                f"val_acc={val_accuracy:.4f} best={best_accuracy:.4f}"
            )
        if stale >= args.patience:
            break

    model.load_state_dict(best_state)
    test_loss, test_accuracy, test_pred, test_true = evaluate(model, test_loader, criterion, device)
    matrix = confusion_matrix(test_true, test_pred, len(COMMAND_ORDER))
    report = classification_report(matrix)

    metadata = {
        "hidden": list(hidden),
        "dropout": args.dropout,
        "feature_dim": FEATURE_DIM,
        "command_order": list(COMMAND_ORDER),
        "command_names": COMMAND_NAMES,
        "command_ids": COMMAND_IDS,
        "mirror_augment": not args.no_mirror_augment,
        "split_mode": split_mode,
        "val_subjects": sorted(parse_subjects(args.val_subjects)),
        "test_subjects": sorted(parse_subjects(args.test_subjects)),
        "samples": {
            "train_original": int(len(train_idx)),
            "train_augmented": int(len(X_train)),
            "val": int(len(val_idx)),
            "test": int(len(test_idx)),
        },
        "train_subject_counts": dict(Counter(subjects[train_idx].tolist())),
        "val_subject_counts": dict(Counter(subjects[val_idx].tolist())),
        "test_subject_counts": dict(Counter(subjects[test_idx].tolist())),
        "epochs_run": epochs_run,
        "best_epoch": best_epoch,
        "val_accuracy": best_accuracy,
        "test_loss": test_loss,
        "test_accuracy": test_accuracy,
        "confusion_matrix": matrix.tolist(),
        "per_class": report,
    }
    save_checkpoint(
        args.out,
        model,
        torch.tensor(mean),
        torch.tensor(std),
        metadata,
    )
    args.metrics_out.parent.mkdir(parents=True, exist_ok=True)
    args.metrics_out.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(
        f"Saved {args.out} | test_acc={test_accuracy:.4f} | "
        f"best_epoch={best_epoch} | train={len(X_train)} val={len(val_idx)} test={len(test_idx)}"
    )
    for command in COMMAND_ORDER:
        row = report[command]
        print(
            f"  {command} {row['name']:<9} "
            f"precision={row['precision']:.3f} recall={row['recall']:.3f} "
            f"f1={row['f1']:.3f} support={row['support']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
