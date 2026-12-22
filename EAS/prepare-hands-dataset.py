#!/usr/bin/env python3
"""Convert HANDS annotations into YOLO hand boxes and gesture crops."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import re
import shutil
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import cv2

from hands_labels import COMMAND_IDS, COMMAND_NAMES, HANDS_CLASS_TO_COMMAND

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "data"

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
EMPTY_BOX_VALUES = {"", "0 0 0 0", "[0 0 0 0]", "0,0,0,0"}


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int


@dataclass
class RowRecord:
    subject: str
    annotation_path: Path
    image_path: Path
    boxes: list[tuple[Box, str]]
    targets: list[tuple[Box, str, str]]


@dataclass
class TargetSample:
    record: RowRecord
    box: Box
    class_name: str
    command: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare HANDS for YOLO hand-gate training and MLP gesture training."
    )
    parser.add_argument(
        "--images-root",
        type=Path,
        required=True,
        help="Directory containing extracted HANDS Subject folders or Color folders.",
    )
    parser.add_argument(
        "--annotations",
        type=Path,
        required=True,
        help="HANDS SubjectN.txt file or directory containing them.",
    )
    parser.add_argument("--out", type=Path, default=DATA_DIR / "yolo_hand")
    parser.add_argument("--gesture-out", type=Path, default=DATA_DIR / "gesture")
    parser.add_argument(
        "--subjects",
        default="",
        help="Comma-separated subject names or numbers, for example Subject1,Subject2.",
    )
    parser.add_argument("--val-subject", default="Subject4")
    parser.add_argument("--test-subject", default="Subject5")
    parser.add_argument(
        "--split-mode",
        choices=("subject", "random"),
        default="subject",
        help="Use subject-wise split or a deterministic random split for small tests.",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--profile",
        choices=("pilot", "full"),
        default="pilot",
        help="Pilot uses fewer samples; full uses more samples.",
    )
    parser.add_argument(
        "--yolo-stride",
        type=int,
        default=5,
        help="Keep every Nth frame per subject and dominant class.",
    )
    parser.add_argument(
        "--yolo-max-per-class-subject",
        type=int,
        default=None,
        help="Maximum YOLO images per subject and dominant class. Default depends on profile.",
    )
    parser.add_argument(
        "--mlp-stride",
        type=int,
        default=3,
        help="Keep every Nth frame per subject and command.",
    )
    parser.add_argument(
        "--mlp-max-per-class-subject",
        type=int,
        default=None,
        help="Maximum gestures per subject and command. Default depends on profile.",
    )
    parser.add_argument("--padding", type=float, default=0.15)
    parser.add_argument(
        "--link-mode",
        choices=("symlink", "copy"),
        default="symlink",
        help="How to place source images into the YOLO dataset.",
    )
    parser.add_argument(
        "--coco-images",
        type=Path,
        default=None,
        help="COCO image directory used for negative examples.",
    )
    parser.add_argument(
        "--coco-annotations",
        type=Path,
        default=None,
        help="COCO instances JSON used to select images without people.",
    )
    parser.add_argument("--max-negatives", type=int, default=None)
    parser.add_argument("--skip-yolo", action="store_true")
    parser.add_argument("--skip-mlp", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Only print the final summary.",
    )
    return parser.parse_args()


def natural_key(text: str) -> list[object]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def effective_limits(args: argparse.Namespace) -> None:
    if args.profile == "pilot":
        if args.yolo_max_per_class_subject is None:
            args.yolo_max_per_class_subject = 20
        if args.mlp_max_per_class_subject is None:
            args.mlp_max_per_class_subject = 40
        if args.max_negatives is None:
            args.max_negatives = 300
    else:
        if args.yolo_max_per_class_subject is None:
            args.yolo_max_per_class_subject = 40
        if args.mlp_max_per_class_subject is None:
            args.mlp_max_per_class_subject = 100
        if args.max_negatives is None:
            args.max_negatives = 500


def normalize_subject_filter(text: str) -> set[str]:
    result = set()
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if token.isdigit():
            token = f"Subject{token}"
        result.add(token)
    return result


def collect_annotation_files(path: Path, subjects: set[str]) -> list[Path]:
    if path.is_file():
        files = [path]
    elif path.is_dir():
        files = [p for p in path.rglob("*.txt") if p.is_file()]
    else:
        raise SystemExit(f"Annotation path not found: {path}")
    if subjects:
        files = [p for p in files if p.stem in subjects]
    files.sort(key=lambda p: natural_key(p.name))
    if not files:
        raise SystemExit(f"No annotation files found under {path}")
    return files


def build_image_index(root: Path) -> dict[str, list[Path]]:
    by_name: dict[str, list[Path]] = defaultdict(list)
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
            by_name[path.name.lower()].append(path)
    return by_name


def filter_subject_candidates(
    candidates: list[Path],
    subject: str,
) -> list[Path]:
    wanted = subject.lower()
    return [
        path
        for path in candidates
        if any(part.lower() == wanted for part in path.parts)
    ]


def find_image(
    annotation_path: str,
    by_name: dict[str, list[Path]],
    subject_hint: str | None = None,
) -> Path | None:
    rel = annotation_path.replace("\\", "/")
    parts = [part for part in rel.split("/") if part not in ("", ".", "..")]
    if not parts:
        return None
    candidates = list(by_name.get(parts[-1].lower(), []))
    if not candidates:
        return None
    if len(candidates) > 1 and subject_hint:
        filtered = filter_subject_candidates(candidates, subject_hint)
        if filtered:
            candidates = filtered
    if len(candidates) > 1:
        suffix = "/".join(parts[-3:]).lower()
        filtered = [p for p in candidates if p.as_posix().lower().endswith(suffix)]
        if filtered:
            candidates = filtered
        else:
            subject = next((p.lower() for p in parts if p.lower().startswith("subject")), "")
            if subject:
                filtered = filter_subject_candidates(candidates, subject)
                if filtered:
                    candidates = filtered
    return sorted(candidates, key=lambda p: natural_key(str(p)))[0]


def parse_box(cell: str) -> Box | None:
    text = cell.strip().strip("[]").strip()
    if text.lower() in EMPTY_BOX_VALUES:
        return None
    parts = text.replace(",", " ").split()
    if len(parts) < 4:
        return None
    try:
        values = [int(round(float(value))) for value in parts[:4]]
    except ValueError:
        return None
    x, y, w, h = values
    if w <= 0 or h <= 0:
        return None
    return Box(x, y, w, h)


def read_annotations(
    files: list[Path],
    by_name: dict[str, list[Path]],
    quiet: bool,
) -> tuple[list[RowRecord], list[tuple[str, str]], int]:
    records: list[RowRecord] = []
    missing: list[tuple[str, str]] = []
    empty_rows = 0
    seen_images: set[Path] = set()
    for annotation in files:
        subject = annotation.stem
        with annotation.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            try:
                header = next(reader)
            except StopIteration:
                continue
            if len(header) < 3:
                print(f"Skipping {annotation}: header has fewer than 3 columns")
                continue
            for row in reader:
                if not row or not row[0].strip():
                    continue
                if len(row) < len(header):
                    row = row + [""] * (len(header) - len(row))
                image_path = find_image(row[0], by_name, subject)
                if image_path is None:
                    missing.append((subject, row[0]))
                    continue
                resolved = image_path.resolve()
                if resolved in seen_images:
                    continue
                boxes: list[tuple[Box, str]] = []
                targets: list[tuple[Box, str, str]] = []
                for index in range(2, len(header)):
                    box = parse_box(row[index])
                    if box is None:
                        continue
                    class_name = header[index].strip()
                    boxes.append((box, class_name))
                    command = HANDS_CLASS_TO_COMMAND.get(class_name)
                    if command is not None:
                        targets.append((box, class_name, command))
                if not boxes:
                    empty_rows += 1
                    continue
                seen_images.add(resolved)
                records.append(RowRecord(subject, annotation, resolved, boxes, targets))
        if not quiet:
            print(f"Parsed {annotation.name}: {len(records)} usable rows so far")
    return records, missing, empty_rows


def sample_records(
    records: list[RowRecord],
    key_fn,
    stride: int,
    max_per_group: int | None,
    seed: int,
) -> list[RowRecord]:
    groups: dict[tuple[str, ...], list[RowRecord]] = defaultdict(list)
    for record in records:
        groups[key_fn(record)].append(record)
    rng = random.Random(seed)
    selected: list[RowRecord] = []
    for key in sorted(groups):
        items = sorted(groups[key], key=lambda row: natural_key(row.image_path.name))
        items = items[:: max(1, stride)]
        if max_per_group and len(items) > max_per_group:
            rng.shuffle(items)
            items = items[:max_per_group]
            items.sort(key=lambda row: natural_key(row.image_path.name))
        selected.extend(items)
    return selected


def make_target_samples(records: list[RowRecord]) -> list[TargetSample]:
    samples: list[TargetSample] = []
    for record in records:
        for box, class_name, command in record.targets:
            samples.append(TargetSample(record, box, class_name, command))
    return samples


def sample_targets(
    samples: list[TargetSample],
    stride: int,
    max_per_group: int | None,
    seed: int,
) -> list[TargetSample]:
    groups: dict[tuple[str, str], list[TargetSample]] = defaultdict(list)
    for sample in samples:
        groups[(sample.record.subject, sample.command)].append(sample)
    rng = random.Random(seed)
    selected: list[TargetSample] = []
    for key in sorted(groups):
        items = sorted(
            groups[key],
            key=lambda sample: (
                natural_key(sample.record.image_path.name),
                sample.class_name,
            ),
        )
        items = items[:: max(1, stride)]
        if max_per_group and len(items) > max_per_group:
            rng.shuffle(items)
            items = items[:max_per_group]
            items.sort(
                key=lambda sample: (
                    natural_key(sample.record.image_path.name),
                    sample.class_name,
                )
            )
        selected.extend(items)
    return selected


def stable_split(key: str, seed: int) -> str:
    digest = hashlib.sha1(f"{seed}:{key}".encode("utf-8")).digest()
    value = int.from_bytes(digest[:4], "big") % 100
    if value < 70:
        return "train"
    if value < 85:
        return "val"
    return "test"


def split_for_record(record: RowRecord, args: argparse.Namespace) -> str:
    if args.split_mode == "random":
        return stable_split(f"{record.subject}:{record.image_path}", args.seed)
    if record.subject == args.test_subject:
        return "test"
    if record.subject == args.val_subject:
        return "val"
    return "train"


def prepare_output(path: Path, overwrite: bool, dry_run: bool) -> None:
    if dry_run:
        return
    if path.exists():
        if not path.is_dir():
            raise SystemExit(f"Output path is not a directory: {path}")
        if any(path.iterdir()):
            if not overwrite:
                raise SystemExit(f"Output directory is not empty: {path}. Use --overwrite.")
            shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def place_file(source: Path, destination: Path, mode: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        destination.unlink()
    if mode == "symlink":
        try:
            os.symlink(source.resolve(), destination)
            return
        except OSError:
            pass
    shutil.copy2(source, destination)


def yolo_box_line(box: Box, width: int, height: int) -> str | None:
    x1 = max(0, box.x - 1)
    y1 = max(0, box.y - 1)
    x2 = min(width, x1 + box.w)
    y2 = min(height, y1 + box.h)
    if x2 <= x1 or y2 <= y1:
        return None
    center_x = ((x1 + x2) / 2.0) / width
    center_y = ((y1 + y2) / 2.0) / height
    box_width = (x2 - x1) / width
    box_height = (y2 - y1) / height
    return f"0 {center_x:.6f} {center_y:.6f} {box_width:.6f} {box_height:.6f}"


def write_yolo_dataset(
    records: list[RowRecord],
    out: Path,
    args: argparse.Namespace,
) -> Counter:
    counts: Counter = Counter()
    if not args.dry_run:
        for split in ("train", "val", "test"):
            (out / "images" / split).mkdir(parents=True, exist_ok=True)
            (out / "labels" / split).mkdir(parents=True, exist_ok=True)
    for record in records:
        image = cv2.imread(str(record.image_path))
        if image is None:
            counts["unreadable"] += 1
            continue
        height, width = image.shape[:2]
        label_lines = []
        for box, _class_name in record.boxes:
            line = yolo_box_line(box, width, height)
            if line is not None:
                label_lines.append(line)
        if not label_lines:
            counts["empty_labels"] += 1
            continue
        split = split_for_record(record, args)
        file_name = f"{record.subject}__{record.image_path.name}"
        destination_name = Path(file_name).with_suffix(".txt").name
        counts[split] += 1
        if args.dry_run:
            continue
        place_file(record.image_path, out / "images" / split / file_name, args.link_mode)
        (out / "labels" / split / destination_name).write_text(
            "\n".join(label_lines) + "\n",
            encoding="utf-8",
        )
    if not args.dry_run:
        yaml_path = out / "hand.yaml"
        yaml_path.write_text(
            f'path: "{out.resolve()}"\n'
            "train: images/train\n"
            "val: images/val\n"
            "test: images/test\n"
            "names:\n"
            "  0: hand\n",
            encoding="utf-8",
        )
    return counts


def crop_with_padding(
    image,
    box: Box,
    padding: float,
):
    height, width = image.shape[:2]
    x1 = max(0, box.x - 1)
    y1 = max(0, box.y - 1)
    x2 = min(width, x1 + box.w)
    y2 = min(height, y1 + box.h)
    if x2 <= x1 or y2 <= y1:
        return None
    pad_x = int((x2 - x1) * max(0.0, padding))
    pad_y = int((y2 - y1) * max(0.0, padding))
    x1 = max(0, x1 - pad_x)
    y1 = max(0, y1 - pad_y)
    x2 = min(width, x2 + pad_x)
    y2 = min(height, y2 + pad_y)
    if x2 <= x1 or y2 <= y1:
        return None
    crop = image[y1:y2, x1:x2]
    if crop.size == 0:
        return None
    return crop, Box(x1, y1, x2 - x1, y2 - y1)


def write_mlp_dataset(
    samples: list[TargetSample],
    out: Path,
    args: argparse.Namespace,
) -> tuple[Counter, list[dict[str, object]]]:
    counts: Counter = Counter()
    manifest: list[dict[str, object]] = []
    seen_crop_paths: set[str] = set()
    for sample in samples:
        record = sample.record
        image = cv2.imread(str(record.image_path))
        if image is None:
            counts["unreadable"] += 1
            continue
        cropped = crop_with_padding(image, sample.box, args.padding)
        if cropped is None:
            counts["bad_crop"] += 1
            continue
        crop, crop_box = cropped
        command_name = COMMAND_NAMES[sample.command]
        stem = f"{record.subject}__{record.image_path.stem}__{sample.class_name}"
        relative_crop = Path("crops") / record.subject / command_name / f"{stem}.jpg"
        suffix = 1
        while relative_crop.as_posix() in seen_crop_paths:
            relative_crop = (
                Path("crops")
                / record.subject
                / command_name
                / f"{stem}_{suffix}.jpg"
            )
            suffix += 1
        seen_crop_paths.add(relative_crop.as_posix())
        counts[sample.command] += 1
        manifest.append(
            {
                "crop_path": relative_crop.as_posix(),
                "source_image": str(record.image_path),
                "subject": record.subject,
                "command": sample.command,
                "label": COMMAND_IDS[command_name],
                "command_name": command_name,
                "class_name": sample.class_name,
                "x": crop_box.x,
                "y": crop_box.y,
                "w": crop_box.w,
                "h": crop_box.h,
            }
        )
        if args.dry_run:
            continue
        destination = out / relative_crop
        destination.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(destination), crop, [cv2.IMWRITE_JPEG_QUALITY, 95])
    if not args.dry_run:
        with (out / "landmarks_manifest.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "crop_path",
                    "source_image",
                    "subject",
                    "command",
                    "label",
                    "command_name",
                    "class_name",
                    "x",
                    "y",
                    "w",
                    "h",
                ],
            )
            writer.writeheader()
            writer.writerows(manifest)
        (out / "classes.json").write_text(
            json.dumps(
                {
                    "command_names": COMMAND_NAMES,
                    "command_ids": COMMAND_IDS,
                    "hands_class_to_command": HANDS_CLASS_TO_COMMAND,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return counts, manifest


def coco_negatives(args: argparse.Namespace) -> list[Path]:
    if args.coco_images is None and args.coco_annotations is None:
        return []
    if args.coco_images is None or args.coco_annotations is None:
        raise SystemExit("Both --coco-images and --coco-annotations are required.")
    if not args.coco_annotations.is_file():
        raise SystemExit(f"COCO annotation not found: {args.coco_annotations}")
    data = json.loads(args.coco_annotations.read_text(encoding="utf-8"))
    categories = {item["id"]: item["name"] for item in data.get("categories", [])}
    person_ids = {
        category_id
        for category_id, name in categories.items()
        if str(name).lower() == "person"
    }
    person_images = {
        item["image_id"]
        for item in data.get("annotations", [])
        if item.get("category_id") in person_ids
    }
    candidates = [
        item
        for item in data.get("images", [])
        if item["id"] not in person_images
    ]
    candidates.sort(key=lambda item: item["file_name"])
    random.Random(args.seed).shuffle(candidates)
    result: list[Path] = []
    for item in candidates:
        path = args.coco_images / item["file_name"]
        if path.is_file():
            result.append(path)
        if args.max_negatives and len(result) >= args.max_negatives:
            break
    return result


def write_negatives(
    negatives: list[Path],
    out: Path,
    args: argparse.Namespace,
) -> Counter:
    counts: Counter = Counter()
    if not args.dry_run:
        for split in ("train", "val", "test"):
            (out / "images" / split).mkdir(parents=True, exist_ok=True)
            (out / "labels" / split).mkdir(parents=True, exist_ok=True)
    for path in negatives:
        split = stable_split(f"coco:{path.name}", args.seed)
        file_name = f"coco_neg__{path.name}"
        label_name = Path(file_name).with_suffix(".txt").name
        counts[split] += 1
        if args.dry_run:
            continue
        place_file(path, out / "images" / split / file_name, args.link_mode)
        (out / "labels" / split / label_name).write_text("", encoding="utf-8")
    return counts


def print_summary(
    records: list[RowRecord],
    missing: list[tuple[str, str]],
    empty_rows: int,
    yolo_counts: Counter | None,
    mlp_counts: Counter | None,
    negatives: Counter | None,
    has_yolo: bool,
    has_mlp: bool,
    dry_run: bool,
) -> None:
    prefix = "Dry run" if dry_run else "Prepared"
    subjects = sorted({record.subject for record in records})
    print(f"{prefix}: {len(records)} annotated images, {len(subjects)} subjects: {', '.join(subjects)}")
    print(f"Missing images: {len(missing)}; empty annotation rows: {empty_rows}")
    if missing:
        print("First missing paths:")
        for subject, path in missing[:5]:
            print(f"  {subject}: {path}")
    if has_yolo:
        counts = yolo_counts or Counter()
        print(
            "YOLO hand gate: "
            f"train={counts['train']} val={counts['val']} test={counts['test']} "
            f"unreadable={counts['unreadable']} empty={counts['empty_labels']}"
        )
    if negatives is not None:
        print(
            "COCO negatives: "
            f"train={negatives['train']} val={negatives['val']} test={negatives['test']}"
        )
    if has_mlp:
        counts = mlp_counts or Counter()
        total = sum(counts[code] for code in COMMAND_NAMES)
        per_command = ", ".join(
            f"{COMMAND_NAMES[code]}={counts[code]}" for code in sorted(COMMAND_NAMES)
        )
        print(f"MLP gesture crops: total={total} ({per_command})")
        if counts["unreadable"] or counts["bad_crop"]:
            print(
                f"MLP skipped: unreadable={counts['unreadable']} bad_crop={counts['bad_crop']}"
            )


def main() -> int:
    args = parse_args()
    effective_limits(args)
    if args.skip_yolo and args.skip_mlp:
        raise SystemExit("Nothing to do: both --skip-yolo and --skip-mlp are set.")
    if not args.skip_yolo and not args.skip_mlp:
        if args.out.resolve() == args.gesture_out.resolve():
            raise SystemExit("--out and --gesture-out must be different directories.")
    if not args.images_root.is_dir():
        raise SystemExit(f"Images root not found: {args.images_root}")
    subjects = normalize_subject_filter(args.subjects)
    annotation_files = collect_annotation_files(args.annotations, subjects)
    available_subjects = {path.stem for path in annotation_files}
    if args.split_mode == "subject":
        if args.val_subject not in available_subjects:
            print(f"Warning: validation subject {args.val_subject} is not in annotations.")
        if args.test_subject not in available_subjects:
            print(f"Warning: test subject {args.test_subject} is not in annotations.")

    by_name = build_image_index(args.images_root)
    records, missing, empty_rows = read_annotations(
        annotation_files,
        by_name,
        args.quiet,
    )
    if not records:
        print("No usable annotated images were found.")
        return 1

    yolo_records: list[RowRecord] | None = None
    yolo_counts: Counter | None = None
    negatives: list[Path] | None = None
    negative_counts: Counter | None = None
    mlp_samples: list[TargetSample] | None = None
    mlp_counts: Counter | None = None

    if not args.skip_yolo:
        yolo_records = sample_records(
            records,
            key_fn=lambda record: (record.subject, record.boxes[0][1]),
            stride=args.yolo_stride,
            max_per_group=args.yolo_max_per_class_subject,
            seed=args.seed,
        )
        prepare_output(args.out, args.overwrite, args.dry_run)
        yolo_counts = write_yolo_dataset(yolo_records, args.out, args)
        negatives = coco_negatives(args)
        if negatives:
            negative_counts = write_negatives(negatives, args.out, args)

    if not args.skip_mlp:
        mlp_samples = sample_targets(
            make_target_samples(records),
            stride=args.mlp_stride,
            max_per_group=args.mlp_max_per_class_subject,
            seed=args.seed,
        )
        prepare_output(args.gesture_out, args.overwrite, args.dry_run)
        mlp_counts, _manifest = write_mlp_dataset(mlp_samples, args.gesture_out, args)

    print_summary(
        records,
        missing,
        empty_rows,
        yolo_counts,
        mlp_counts,
        negative_counts,
        not args.skip_yolo,
        not args.skip_mlp,
        args.dry_run,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
