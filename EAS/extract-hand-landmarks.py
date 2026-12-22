#!/usr/bin/env python3
"""Extract normalized MediaPipe landmarks from prepared HANDS gesture crops."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np

from gesture_mlp import FEATURE_DIM, landmarks_from_mediapipe, normalize_landmarks

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_MP_MODEL = SCRIPT_DIR / "models" / "hand_landmarker.task"
DEFAULT_DATA_DIR = SCRIPT_DIR / "data" / "gesture"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run MediaPipe HandLandmarker on crops from prepare-hands-dataset.py."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_DATA_DIR / "landmarks_manifest.csv",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_DATA_DIR / "hands_landmarks.npz",
    )
    parser.add_argument("--mp-model", type=Path, default=DEFAULT_MP_MODEL)
    parser.add_argument("--num-hands", type=int, default=1)
    parser.add_argument("--min-det-conf", type=float, default=0.3)
    parser.add_argument("--min-presence-conf", type=float, default=0.3)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--quiet", action="store_true")
    return parser.parse_args()


def resolve_crop(manifest: Path, crop_path: str) -> Path:
    candidate = manifest.parent / crop_path
    if candidate.is_file():
        return candidate
    return Path(crop_path)


def select_landmarks(result, num_hands: int):
    if not result.hand_landmarks:
        return None, ""
    scores = []
    for index in range(len(result.hand_landmarks)):
        score = 0.0
        if index < len(result.handedness) and result.handedness[index]:
            score = float(getattr(result.handedness[index][0], "score", 0.0))
        scores.append(score)
    best = int(np.argmax(scores)) if scores else 0
    best = min(best, max(1, num_hands) - 1, len(result.hand_landmarks) - 1)
    handedness = ""
    if best < len(result.handedness) and result.handedness[best]:
        handedness = str(getattr(result.handedness[best][0], "category_name", ""))
    return result.hand_landmarks[best], handedness


def main() -> int:
    args = parse_args()
    if not args.manifest.is_file():
        raise SystemExit(f"Manifest not found: {args.manifest}")
    if not args.mp_model.is_file():
        raise SystemExit(f"MediaPipe model not found: {args.mp_model}")

    base_options = mp.tasks.BaseOptions(model_asset_path=str(args.mp_model))
    options = mp.tasks.vision.HandLandmarkerOptions(
        base_options=base_options,
        running_mode=mp.tasks.vision.RunningMode.IMAGE,
        num_hands=max(1, args.num_hands),
        min_hand_detection_confidence=args.min_det_conf,
        min_hand_presence_confidence=args.min_presence_conf,
    )
    landmarker = mp.tasks.vision.HandLandmarker.create_from_options(options)

    features: list[np.ndarray] = []
    labels: list[int] = []
    commands: list[str] = []
    command_names: list[str] = []
    subjects: list[str] = []
    class_names: list[str] = []
    handedness_values: list[str] = []
    crop_paths: list[str] = []
    source_images: list[str] = []
    failures: list[dict[str, str]] = []
    counts: Counter = Counter()

    with args.manifest.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if args.limit:
        rows = rows[: args.limit]

    try:
        for index, row in enumerate(rows, start=1):
            counts["total"] += 1
            crop_path = resolve_crop(args.manifest, row["crop_path"])
            image = cv2.imread(str(crop_path))
            if image is None:
                counts["unreadable"] += 1
                failures.append(
                    {
                        "crop_path": row["crop_path"],
                        "subject": row["subject"],
                        "command": row["command"],
                        "reason": "unreadable",
                    }
                )
                continue
            rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
            result = landmarker.detect(mp_image)
            landmarks, handedness = select_landmarks(result, args.num_hands)
            if landmarks is None or len(landmarks) < 21:
                counts["no_hand"] += 1
                failures.append(
                    {
                        "crop_path": row["crop_path"],
                        "subject": row["subject"],
                        "command": row["command"],
                        "reason": "no_hand",
                    }
                )
                continue
            points = landmarks_from_mediapipe(landmarks[:21])
            features.append(normalize_landmarks(points))
            labels.append(int(row["label"]))
            commands.append(row["command"])
            command_names.append(row["command_name"])
            subjects.append(row["subject"])
            class_names.append(row["class_name"])
            handedness_values.append(handedness)
            crop_paths.append(row["crop_path"])
            source_images.append(row["source_image"])
            counts["success"] += 1
            if not args.quiet and index % 100 == 0:
                print(f"Processed {index}/{len(rows)} crops")
    finally:
        landmarker.close()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        args.out,
        X=np.asarray(features, dtype=np.float32).reshape(-1, FEATURE_DIM),
        y=np.asarray(labels, dtype=np.int64),
        command=np.asarray(commands, dtype=str),
        command_name=np.asarray(command_names, dtype=str),
        subject=np.asarray(subjects, dtype=str),
        class_name=np.asarray(class_names, dtype=str),
        handedness=np.asarray(handedness_values, dtype=str),
        crop_path=np.asarray(crop_paths, dtype=str),
        source_image=np.asarray(source_images, dtype=str),
    )

    failures_path = args.out.parent / "failed_landmarks.csv"
    with failures_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["crop_path", "subject", "command", "reason"],
        )
        writer.writeheader()
        writer.writerows(failures)

    summary = {
        "manifest": str(args.manifest),
        "output": str(args.out),
        "total": counts["total"],
        "success": counts["success"],
        "no_hand": counts["no_hand"],
        "unreadable": counts["unreadable"],
        "per_command": {
            name: sum(1 for value in commands if value == code)
            for code, name in sorted({row["command"]: row["command_name"] for row in rows}.items())
        },
        "failures": str(failures_path),
    }
    (args.out.parent / "landmark_extraction.json").write_text(
        json.dumps(summary, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"Saved {counts['success']} landmark samples to {args.out} "
        f"(no_hand={counts['no_hand']}, unreadable={counts['unreadable']})"
    )
    if counts["success"] == 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
