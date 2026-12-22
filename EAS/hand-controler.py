import argparse
import csv
import math
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
import serial
from serial.tools import list_ports
from ultralytics import YOLO

from gesture_mlp import load_checkpoint, mirror_command, predict_landmarks

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_YOLO_MODEL = SCRIPT_DIR / "models" / "hand_gate.pt"
DEFAULT_MP_MODEL = SCRIPT_DIR / "models" / "hand_landmarker.task"
DEFAULT_MLP_MODEL = SCRIPT_DIR / "models" / "gesture_mlp.pt"

COMMAND_LABELS = {
    "0": "BERHENTI",
    "1": "MAJU",
    "2": "KIRI",
    "3": "KANAN",
    "4": "MUNDUR",
}

FINGER_CHAINS = (
    (2, 3, 4),
    (5, 6, 8),
    (9, 10, 12),
    (13, 14, 16),
    (17, 18, 20),
)

PALM_LANDMARKS = (0, 5, 9, 13, 17)

STATUS_OK = "OK"
STATUS_GATE_FAIL = "GATE_FAIL"
STATUS_NO_LANDMARK = "NO_LANDMARK"
STATUS_LOW_CONF = "LOW_CONF"
STATUS_MLP_ERROR = "MLP_ERROR"


@dataclass
class HandDetection:
    box: tuple[int, int, int, int]
    score: float
    landmarks: list[tuple[int, int]] | None = None
    landmarks_3d: np.ndarray | None = None
    handedness: str = ""
    finger_count: int = -1
    gesture: str = ""
    palm_center: tuple[int, int] | None = None
    source: str = ""
    is_target: bool = False
    gate_score: float = 0.0
    command: str = ""
    command_conf: float = 0.0
    command_probs: np.ndarray | None = None
    status: str = ""


@dataclass
class DetectionOutcome:
    hands: list[HandDetection]
    status: str
    gate_score: float = 0.0


def angle_degrees(a: tuple[int, int], b: tuple[int, int], c: tuple[int, int]) -> float:
    ax, ay = a[0] - b[0], a[1] - b[1]
    cx, cy = c[0] - b[0], c[1] - b[1]
    norm_a = math.hypot(ax, ay)
    norm_c = math.hypot(cx, cy)
    if norm_a == 0 or norm_c == 0:
        return 0.0
    cosine = (ax * cx + ay * cy) / (norm_a * norm_c)
    cosine = max(-1.0, min(1.0, cosine))
    return math.degrees(math.acos(cosine))


def count_extended_fingers(landmarks: list[tuple[int, int]], threshold: float) -> int:
    count = 0
    for mcp, pip, tip in FINGER_CHAINS:
        if angle_degrees(landmarks[mcp], landmarks[pip], landmarks[tip]) >= threshold:
            count += 1
    return count


def gesture_from_count(count: int) -> str:
    return {
        0: "Kepalan",
        1: "1 jari",
        2: "2 jari",
        3: "3 jari",
        4: "4 jari",
        5: "Telapak terbuka",
    }.get(count, "Tidak terbaca")


def box_area(box: tuple[int, int, int, int]) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def crop_with_padding(
    frame: np.ndarray,
    box: tuple[int, int, int, int],
    padding: float,
) -> tuple[np.ndarray, tuple[int, int, int, int]] | None:
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = box
    box_width = max(1, x2 - x1)
    box_height = max(1, y2 - y1)
    pad_x = int(box_width * padding)
    pad_y = int(box_height * padding)
    x1 = max(0, x1 - pad_x)
    y1 = max(0, y1 - pad_y)
    x2 = min(width, x2 + pad_x)
    y2 = min(height, y2 + pad_y)
    if x2 <= x1 or y2 <= y1:
        return None
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return None
    return crop, (x1, y1, x2 - x1, y2 - y1)


def find_serial_port() -> str | None:
    candidates = []
    for port in list_ports.comports():
        device = (port.device or "").lower()
        description = (port.description or "").lower()
        hardware = (port.hwid or "").lower()
        if "bluetooth" in device or "bluetooth" in description:
            continue
        if "debug-console" in device:
            continue
        haystack = f"{device} {description} {hardware}"
        keywords = ("usbserial", "usbmodem", "cp210", "ch340", "ftdi", "wch", "uart")
        if any(keyword in haystack for keyword in keywords):
            candidates.append(port.device)
    return candidates[0] if candidates else None


class SerialLink:
    def __init__(self, port: str | None, baudrate: int, dry_run: bool) -> None:
        self.dry_run = dry_run
        self.min_interval = 0.05
        self.heartbeat_interval = 0.15
        self.last_command: str | None = None
        self.last_sent_at = 0.0
        self.ser: serial.Serial | None = None
        if not dry_run and port:
            self.ser = serial.Serial(port, baudrate, timeout=0.05)

    def send(self, command: str, now: float | None = None, force: bool = False) -> None:
        if self.ser is None:
            return
        now = time.monotonic() if now is None else now
        same_command = command == self.last_command
        if not force and same_command and now - self.last_sent_at < self.heartbeat_interval:
            return
        if not force and now - self.last_sent_at < self.min_interval:
            return
        try:
            self.ser.write(command.encode("ascii"))
            self.ser.flush()
            self.last_command = command
            self.last_sent_at = now
        except serial.SerialException as exc:
            print(f"Serial error: {exc}")
            self.ser = None

    def close(self) -> None:
        if self.ser is not None:
            self.send("0", force=True)
            try:
                self.ser.close()
            except serial.SerialException:
                pass
            self.ser = None


class CommandDecider:
    def __init__(
        self,
        deadzone: float,
        switch_margin: float,
        stable_frames: int,
        lost_timeout: float,
    ) -> None:
        deadzone = max(0.01, min(0.45, deadzone))
        self.left_limit = 0.5 - deadzone
        self.right_limit = 0.5 + deadzone
        self.switch_margin = switch_margin
        self.stable_frames = max(1, stable_frames)
        self.lost_timeout = lost_timeout
        self.last_command = "0"
        self.candidate: str | None = None
        self.candidate_count = 0
        self.last_seen = 0.0

    def _zone(self, hand_x: float) -> str:
        if self.last_command == "2":
            if hand_x > self.left_limit + self.switch_margin:
                return "3" if hand_x > self.right_limit else "1"
            return "2"
        if self.last_command == "3":
            if hand_x < self.right_limit - self.switch_margin:
                return "2" if hand_x < self.left_limit else "1"
            return "3"
        if hand_x < self.left_limit:
            return "2"
        if hand_x > self.right_limit:
            return "3"
        return "1"

    def update(
        self,
        hand_x: float | None,
        now: float,
        forced_command: str | None = None,
    ) -> str:
        if hand_x is not None:
            self.last_seen = now
        if forced_command is not None:
            raw_command = forced_command
        elif hand_x is None:
            if now - self.last_seen < self.lost_timeout:
                return self.last_command
            raw_command = "0"
        else:
            raw_command = self._zone(hand_x)

        if raw_command == self.last_command:
            self.candidate = None
            self.candidate_count = 0
            return self.last_command

        if raw_command == self.candidate:
            self.candidate_count += 1
        else:
            self.candidate = raw_command
            self.candidate_count = 1

        if self.candidate_count >= self.stable_frames:
            self.last_command = raw_command
            self.candidate = None
            self.candidate_count = 0
        return self.last_command


class GestureClassifier:
    def __init__(self, model_path: Path, device: str) -> None:
        self.device = device
        self.model, self.mean, self.std, checkpoint = load_checkpoint(model_path, device)
        self.metadata = checkpoint.get("metadata", {})

    def predict(self, landmarks: np.ndarray) -> tuple[str, float, np.ndarray]:
        return predict_landmarks(
            self.model,
            self.mean,
            self.std,
            landmarks,
            self.device,
        )


class GestureCommandFilter:
    def __init__(self, stable_frames: int, mirror: bool) -> None:
        self.stable_frames = max(1, stable_frames)
        self.mirror = mirror
        self.last_command = "0"
        self.candidate: str | None = None
        self.candidate_count = 0

    def update(self, target: HandDetection | None) -> str:
        if target is None or target.status != STATUS_OK or not target.command:
            self.last_command = "0"
            self.candidate = None
            self.candidate_count = 0
            return "0"

        command = target.command
        if self.mirror:
            command = mirror_command(command)
        if command == "0":
            self.last_command = "0"
            self.candidate = None
            self.candidate_count = 0
            return "0"

        if command == self.last_command:
            self.candidate = None
            self.candidate_count = 0
            return self.last_command

        if command == self.candidate:
            self.candidate_count += 1
        else:
            self.candidate = command
            self.candidate_count = 1

        if self.candidate_count >= self.stable_frames:
            self.last_command = command
            self.candidate = None
            self.candidate_count = 0
        return self.last_command


@dataclass
class VirtualRobot:
    x: float = 0.5
    y: float = 0.5
    heading: float = 0.0
    trail: list[tuple[float, float]] = field(default_factory=list)
    max_trail: int = 120

    def reset(self) -> None:
        self.x = 0.5
        self.y = 0.5
        self.heading = 0.0
        self.trail.clear()

    def update(self, command: str, dt: float, speed: float, turn_rate: float) -> None:
        if command == "1":
            radians = math.radians(self.heading)
            self.x += math.sin(radians) * speed * dt
            self.y -= math.cos(radians) * speed * dt
            self.x = max(0.03, min(0.97, self.x))
            self.y = max(0.03, min(0.97, self.y))
        elif command == "4":
            radians = math.radians(self.heading)
            self.x -= math.sin(radians) * speed * dt
            self.y += math.cos(radians) * speed * dt
            self.x = max(0.03, min(0.97, self.x))
            self.y = max(0.03, min(0.97, self.y))
        elif command == "2":
            self.heading -= turn_rate * dt
        elif command == "3":
            self.heading += turn_rate * dt
        self.heading %= 360.0
        self.trail.append((self.x, self.y))
        if len(self.trail) > self.max_trail:
            self.trail.pop(0)


class HybridHandDetector:
    def __init__(
        self,
        args: argparse.Namespace,
        device: str,
        classifier: GestureClassifier | None = None,
    ) -> None:
        self.args = args
        self.device = device
        self.classifier = classifier
        self.yolo = YOLO(str(args.yolo_model))
        base_options = mp.tasks.BaseOptions(model_asset_path=str(args.mp_model))
        options = mp.tasks.vision.HandLandmarkerOptions(
            base_options=base_options,
            running_mode=mp.tasks.vision.RunningMode.VIDEO,
            num_hands=args.max_hands,
            min_hand_detection_confidence=args.mp_det_conf,
            min_hand_presence_confidence=args.mp_presence_conf,
            min_tracking_confidence=args.mp_track_conf,
        )
        self.landmarker = mp.tasks.vision.HandLandmarker.create_from_options(options)
        self.timestamp_ms = 0
        self.connections = mp.tasks.vision.HandLandmarksConnections.HAND_CONNECTIONS

    def close(self) -> None:
        try:
            self.landmarker.close()
        except Exception:
            pass

    def _next_timestamp(self) -> int:
        self.timestamp_ms = max(self.timestamp_ms + 1, int(time.monotonic() * 1000))
        return self.timestamp_ms

    def _run_mediapipe(self, bgr_image: np.ndarray):
        rgb_image = cv2.cvtColor(bgr_image, cv2.COLOR_BGR2RGB)
        rgb_image = np.ascontiguousarray(rgb_image)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_image)
        return self.landmarker.detect_for_video(mp_image, self._next_timestamp())

    def _yolo_detect(self, frame: np.ndarray) -> list[HandDetection]:
        results = self.yolo.predict(
            source=frame,
            conf=self.args.yolo_conf,
            imgsz=self.args.yolo_imgsz,
            verbose=False,
            device=self.device,
        )
        detections: list[HandDetection] = []
        if not results:
            return detections
        boxes = results[0].boxes
        if boxes is None:
            return detections
        for box in boxes:
            score = float(box.conf[0])
            x1, y1, x2, y2 = (int(value) for value in box.xyxy[0].tolist())
            detections.append(
                HandDetection(
                    box=(x1, y1, x2, y2),
                    score=score,
                    source="yolo",
                )
            )
        detections.sort(key=lambda item: item.score, reverse=True)
        return detections

    def _build_hands(
        self,
        result,
        offset_x: int,
        offset_y: int,
        region_width: int,
        region_height: int,
        default_score: float | None,
        mirrored: bool,
    ) -> list[HandDetection]:
        hands: list[HandDetection] = []
        for index, landmarks in enumerate(result.hand_landmarks):
            raw_points = np.asarray(
                [[float(item.x), float(item.y), float(item.z)] for item in landmarks],
                dtype=np.float32,
            )
            if raw_points.shape[0] < 21:
                continue
            points = [
                (
                    int(landmark.x * region_width) + offset_x,
                    int(landmark.y * region_height) + offset_y,
                )
                for landmark in landmarks
            ]
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            box = (min(xs), min(ys), max(xs), max(ys))
            handedness = ""
            score = default_score
            if index < len(result.handedness) and result.handedness[index]:
                category = result.handedness[index][0]
                handedness = str(getattr(category, "category_name", ""))
                if score is None:
                    score = float(getattr(category, "score", 0.0))
            if mirrored:
                if handedness == "Left":
                    handedness = "Right"
                elif handedness == "Right":
                    handedness = "Left"
            palm_x = sum(points[item][0] for item in PALM_LANDMARKS) // len(PALM_LANDMARKS)
            palm_y = sum(points[item][1] for item in PALM_LANDMARKS) // len(PALM_LANDMARKS)
            finger_count = count_extended_fingers(points, self.args.finger_angle)

            command = ""
            command_conf = 0.0
            command_probs = None
            status = STATUS_OK
            if self.classifier is not None:
                try:
                    command, command_conf, command_probs = self.classifier.predict(raw_points)
                    if command_conf < self.args.mlp_conf:
                        status = STATUS_LOW_CONF
                except Exception:
                    command = ""
                    command_conf = 0.0
                    command_probs = None
                    status = STATUS_MLP_ERROR

            hands.append(
                HandDetection(
                    box=box,
                    score=0.0 if score is None else score,
                    landmarks=points,
                    landmarks_3d=raw_points,
                    handedness=handedness,
                    finger_count=finger_count,
                    gesture=gesture_from_count(finger_count),
                    palm_center=(palm_x, palm_y),
                    source="mediapipe",
                    gate_score=0.0 if default_score is None else default_score,
                    command=command,
                    command_conf=command_conf,
                    command_probs=command_probs,
                    status=status,
                )
            )
        return hands

    def _enrich_target(
        self,
        frame: np.ndarray,
        target: HandDetection,
        mirrored: bool,
    ) -> HandDetection | None:
        crop_info = crop_with_padding(frame, target.box, self.args.crop_padding)
        if crop_info is None:
            return None
        crop, (offset_x, offset_y, crop_width, crop_height) = crop_info
        result = self._run_mediapipe(crop)
        hands = self._build_hands(
            result,
            offset_x,
            offset_y,
            crop_width,
            crop_height,
            target.score,
            mirrored,
        )
        if not hands:
            return None
        enriched = max(hands, key=lambda hand: (hand.score, box_area(hand.box)))
        enriched.box = target.box
        enriched.gate_score = target.score
        suffix = "+mlp" if self.classifier is not None else ""
        enriched.source = f"yolo+mediapipe{suffix}"
        return enriched

    def detect(self, frame: np.ndarray, mirrored: bool) -> DetectionOutcome:
        detections = self._yolo_detect(frame)
        if not detections:
            return DetectionOutcome([], STATUS_GATE_FAIL, 0.0)

        target = max(
            detections,
            key=lambda hand: (hand.score, box_area(hand.box)),
        )
        target.is_target = True
        enriched = self._enrich_target(frame, target, mirrored)
        if enriched is None:
            return DetectionOutcome([], STATUS_NO_LANDMARK, target.score)
        enriched.is_target = True
        return DetectionOutcome([enriched], enriched.status, target.score)


def resolve_device(name: str) -> str:
    import torch

    if name != "auto":
        return name
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def draw_hand(
    frame: np.ndarray,
    hand: HandDetection,
    connections,
    color: tuple[int, int, int],
) -> None:
    x1, y1, x2, y2 = hand.box
    thickness = 3 if hand.is_target else 1
    cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)
    if hand.landmarks:
        for connection in connections:
            start = hand.landmarks[connection.start]
            end = hand.landmarks[connection.end]
            cv2.line(frame, start, end, color, 2)
        for point in hand.landmarks:
            cv2.circle(frame, point, 4, (255, 255, 255), -1)
            cv2.circle(frame, point, 5, color, 1)
    label = f"{hand.handedness or 'Tangan'} {hand.score:.2f}"
    if hand.command:
        command_label = COMMAND_LABELS.get(hand.command, hand.command)
        label = f"{label} | {command_label} {hand.command_conf:.2f}"
    elif hand.finger_count >= 0:
        label = f"{label} | {hand.finger_count} jari | {hand.gesture}"
    if hand.status and hand.status != STATUS_OK:
        label = f"{label} | {hand.status}"
    cv2.putText(
        frame,
        label,
        (x1, max(24, y1 - 10)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        color,
        2,
    )


def draw_hud(
    frame: np.ndarray,
    command: str,
    target: HandDetection | None,
    fps: float,
    source: str,
    dry_run: bool,
    deadzone: float,
    mode_label: str | None = None,
    status: str = "",
    gate_score: float | None = None,
    command_conf: float | None = None,
) -> None:
    height, width = frame.shape[:2]
    left_limit = int(width * (0.5 - deadzone))
    right_limit = int(width * (0.5 + deadzone))
    cv2.line(frame, (left_limit, 0), (left_limit, height), (80, 80, 80), 1)
    cv2.line(frame, (right_limit, 0), (right_limit, height), (80, 80, 80), 1)

    command_label = COMMAND_LABELS.get(command, command)
    cv2.putText(
        frame,
        f"Perintah: {command_label}",
        (12, 32),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (0, 255, 0),
        2,
    )
    if target is not None:
        finger_text = f"Jari: {target.finger_count}" if target.finger_count >= 0 else "Jari: ?"
        palm_x = None
        if target.palm_center is not None:
            palm_x = target.palm_center[0]
        else:
            palm_x = (target.box[0] + target.box[2]) // 2
        palm_text = f"{palm_x / width:.2f}"
        if target.command:
            gesture_text = (
                f"{COMMAND_LABELS.get(target.command, target.command)} "
                f"{target.command_conf:.2f}"
            )
        else:
            gesture_text = target.gesture or "Tidak terbaca"
        info = f"{gesture_text} | {finger_text} | x={palm_text} | {target.source}"
    else:
        info = "Tangan tidak terdeteksi"
        if status:
            info = f"{info} ({status})"
    cv2.putText(frame, info, (12, 62), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 0), 2)
    details = []
    if status:
        details.append(f"status: {status}")
    if gate_score is not None:
        details.append(f"gate: {gate_score:.2f}")
    if command_conf is not None:
        details.append(f"MLP: {command_conf:.2f}")
    if details:
        cv2.putText(
            frame,
            " | ".join(details),
            (12, 88),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (200, 200, 200),
            2,
        )
    mode = mode_label or ("DRY-RUN" if dry_run else "SERIAL")
    cv2.putText(
        frame,
        f"FPS: {fps:.1f} | {mode} | sumber: {source}",
        (12, height - 14),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (200, 200, 200),
        2,
    )


def draw_virtual_robot(
    robot: VirtualRobot,
    command: str,
    hand_x: float | None,
    target: HandDetection | None,
) -> np.ndarray:
    size = 480
    margin = 34
    canvas = np.full((size, size, 3), 242, dtype=np.uint8)
    usable = size - 2 * margin

    for step in range(0, usable + 1, usable // 6):
        position = margin + step
        cv2.line(canvas, (position, margin), (position, size - margin), (220, 220, 220), 1)
        cv2.line(canvas, (margin, position), (size - margin, position), (220, 220, 220), 1)

    def to_pixel(nx: float, ny: float) -> tuple[int, int]:
        return margin + int(nx * usable), margin + int(ny * usable)

    for index in range(1, len(robot.trail)):
        cv2.line(
            canvas,
            to_pixel(*robot.trail[index - 1]),
            to_pixel(*robot.trail[index]),
            (170, 170, 255),
            2,
        )

    center_x, center_y = to_pixel(robot.x, robot.y)
    radians = math.radians(robot.heading)
    tip = (
        center_x + int(math.sin(radians) * 34),
        center_y - int(math.cos(radians) * 34),
    )
    left = (
        center_x + int(math.sin(radians + 2.5) * 23),
        center_y - int(math.cos(radians + 2.5) * 23),
    )
    right = (
        center_x + int(math.sin(radians - 2.5) * 23),
        center_y - int(math.cos(radians - 2.5) * 23),
    )
    if command == "1":
        color = (0, 160, 0)
    elif command == "4":
        color = (255, 120, 0)
    else:
        color = (40, 40, 200)
    points = np.array([tip, left, right], dtype=np.int32)
    cv2.fillConvexPoly(canvas, points, color)
    cv2.circle(canvas, (center_x, center_y), 9, (60, 60, 60), -1)
    cv2.circle(canvas, tip, 5, (0, 0, 0), -1)

    status = COMMAND_LABELS.get(command, command)
    cv2.putText(
        canvas,
        f"Robot virtual | {status}",
        (14, 26),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.7,
        (20, 20, 20),
        2,
    )
    cv2.putText(
        canvas,
        f"Posisi: {robot.x:.2f}, {robot.y:.2f} | Arah: {robot.heading:.0f} deg",
        (14, 52),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (60, 60, 60),
        1,
    )
    hand_text = "tidak ada" if hand_x is None else f"{hand_x:.2f}"
    finger_text = "?" if target is None or target.finger_count < 0 else str(target.finger_count)
    cv2.putText(
        canvas,
        f"Tangan x: {hand_text} | Jari: {finger_text}",
        (14, size - 34),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (60, 60, 60),
        1,
    )
    cv2.putText(
        canvas,
        "r=reset | q=keluar",
        (14, size - 12),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (120, 120, 120),
        1,
    )
    return canvas


def select_target(hands: list[HandDetection]) -> HandDetection | None:
    if not hands:
        return None
    for hand in hands:
        if hand.is_target:
            return hand
    return max(hands, key=lambda hand: (hand.score, box_area(hand.box)))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Kontrol robot: YOLO gate + MediaPipe HandLandmarker + MLP gesture"
    )
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--image", type=str, default=None)
    parser.add_argument("--yolo-model", type=str, default=str(DEFAULT_YOLO_MODEL))
    parser.add_argument("--mp-model", type=str, default=str(DEFAULT_MP_MODEL))
    parser.add_argument("--yolo-conf", type=float, default=0.40, help="Ambang confidence YOLO gate")
    parser.add_argument("--yolo-imgsz", type=int, default=640)
    parser.add_argument(
        "--crop-padding",
        type=float,
        default=0.15,
        help="Padding crop YOLO untuk MediaPipe; default disamakan dengan dataset training",
    )
    parser.add_argument("--finger-angle", type=float, default=140.0)
    parser.add_argument(
        "--backward-fingers",
        type=int,
        default=0,
        help="Hanya mode rules: jumlah jari untuk mundur; -1 menonaktifkan",
    )
    parser.add_argument(
        "--gesture-mode",
        choices=("auto", "mlp", "rules"),
        default="auto",
        help="auto: MLP jika checkpoint ada; mlp: wajib MLP; rules: perilaku lama",
    )
    parser.add_argument("--mlp-model", type=str, default=str(DEFAULT_MLP_MODEL))
    parser.add_argument("--mlp-conf", type=float, default=0.60)
    parser.add_argument(
        "--mlp-device",
        choices=("auto", "cpu", "mps", "cuda"),
        default="cpu",
    )
    parser.add_argument("--mp-det-conf", type=float, default=0.5)
    parser.add_argument("--mp-presence-conf", type=float, default=0.5)
    parser.add_argument("--mp-track-conf", type=float, default=0.5)
    parser.add_argument("--max-hands", type=int, default=2)
    parser.add_argument("--device", choices=("auto", "cpu", "mps", "cuda"), default="auto")
    parser.add_argument("--deadzone", type=float, default=0.10)
    parser.add_argument("--switch-margin", type=float, default=0.03)
    parser.add_argument("--stable-frames", type=int, default=3)
    parser.add_argument(
        "--lost-timeout",
        type=float,
        default=0.5,
        help="Hanya mode rules; mode MLP selalu stop instan saat target hilang",
    )
    parser.add_argument("--send-interval", type=float, default=0.15)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--sim-speed", type=float, default=0.18)
    parser.add_argument("--sim-turn", type=float, default=90.0)
    parser.add_argument("--log-commands", type=str, default=None)
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--serial-port", type=str, default=None)
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--mirror", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--list-ports", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.list_ports:
        ports = list(list_ports.comports())
        if not ports:
            print("Tidak ada port serial yang terdeteksi.")
        for port in ports:
            print(f"{port.device} | {port.description} | {port.hwid}")
        return 0

    for model_path in (Path(args.yolo_model), Path(args.mp_model)):
        if not model_path.is_file():
            print(f"Model tidak ditemukan: {model_path}")
            return 1

    mlp_path = Path(args.mlp_model)
    mlp_available = mlp_path.is_file()
    if args.gesture_mode == "mlp" and not mlp_available:
        print(f"Model MLP tidak ditemukan: {mlp_path}")
        return 1
    use_mlp = args.gesture_mode == "mlp" or (
        args.gesture_mode == "auto" and mlp_available
    )
    if args.gesture_mode == "auto" and not mlp_available:
        print("Checkpoint MLP belum ada; memakai mode rules.")
    if use_mlp and args.backward_fingers >= 0:
        print("--backward-fingers diabaikan pada mode MLP.")

    serial_port = None
    use_serial = not args.dry_run and not args.simulate
    if use_serial:
        serial_port = args.serial_port or find_serial_port()
        if serial_port is None:
            print("Port serial tidak ditemukan. Gunakan --dry-run, --simulate, atau --serial-port.")
            return 1
        print(f"Terhubung ke {serial_port} pada {args.baud} baudrate.")
    elif args.simulate:
        print("Mode simulasi: serial tidak dibuka.")
    else:
        print("Mode dry-run: serial tidak dibuka.")

    device = resolve_device(args.device)
    print(f"Model YOLO: {args.yolo_model}")
    print(f"Model MediaPipe: {args.mp_model}")
    print(f"Device YOLO: {device}")

    classifier = None
    if use_mlp:
        mlp_device = resolve_device(args.mlp_device)
        print(f"Model MLP: {mlp_path} (device {mlp_device})")
        try:
            classifier = GestureClassifier(mlp_path, mlp_device)
        except Exception as exc:
            print(f"Gagal memuat model MLP: {exc}")
            return 1
    else:
        print("Model MLP: nonaktif (mode rules)")

    try:
        detector = HybridHandDetector(args, device, classifier)
    except Exception as exc:
        print(f"Gagal memuat model: {exc}")
        return 1

    try:
        link = SerialLink(serial_port, args.baud, args.dry_run or args.simulate)
    except Exception as exc:
        detector.close()
        print(f"Gagal membuka serial: {exc}")
        return 1

    link.heartbeat_interval = args.send_interval
    decider = CommandDecider(
        args.deadzone,
        args.switch_margin,
        args.stable_frames,
        args.lost_timeout,
    )
    gesture_filter = (
        GestureCommandFilter(args.stable_frames, args.mirror) if use_mlp else None
    )
    mode_name = "mlp" if use_mlp else "rules"
    robot = VirtualRobot() if args.simulate else None

    log_file = None
    log_writer = None
    if args.log_commands:
        try:
            log_file = open(args.log_commands, "w", newline="", encoding="utf-8")
            log_writer = csv.writer(log_file)
            log_writer.writerow(
                [
                    "waktu",
                    "perintah",
                    "mode",
                    "tangan_x",
                    "jari",
                    "gate",
                    "mlp_command",
                    "mlp_conf",
                    "status",
                    "sumber",
                ]
            )
        except OSError as exc:
            print(f"Gagal membuka file log: {exc}")

    last_reported_command: str | None = None

    capture: cv2.VideoCapture | None = None
    static_frame: np.ndarray | None = None
    if args.image:
        static_frame = cv2.imread(args.image)
        if static_frame is None:
            print(f"Gambar tidak bisa dibaca: {args.image}")
            link.close()
            detector.close()
            return 1
    else:
        capture = cv2.VideoCapture(args.camera)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
        if not capture.isOpened():
            print(f"Kamera {args.camera} tidak bisa dibuka.")
            link.close()
            detector.close()
            return 1

    fps = 0.0
    previous_time = time.monotonic()
    source = "yolo"
    frame_count = 0

    try:
        while True:
            if static_frame is not None:
                frame = static_frame.copy()
            else:
                success, frame = capture.read()
                if not success:
                    print("Gagal membaca frame kamera.")
                    break
            if args.mirror:
                frame = cv2.flip(frame, 1)

            now = time.monotonic()
            dt = max(1e-6, now - previous_time)
            outcome = detector.detect(frame, args.mirror)
            hands = outcome.hands
            target = select_target(hands)
            hand_x = None
            if target is not None:
                if target.palm_center is not None:
                    hand_x = target.palm_center[0] / frame.shape[1]
                else:
                    hand_x = ((target.box[0] + target.box[2]) / 2) / frame.shape[1]
            if gesture_filter is not None:
                command = gesture_filter.update(target)
            elif target is None or outcome.status != STATUS_OK:
                command = "0"
                decider.last_command = "0"
                decider.candidate = None
                decider.candidate_count = 0
            else:
                forced_command = None
                if (
                    args.backward_fingers >= 0
                    and target.finger_count == args.backward_fingers
                ):
                    forced_command = "4"
                command = decider.update(hand_x, now, forced_command)
            force_stop = command == "0" and link.last_command != "0"
            link.send(command, now, force=force_stop)

            if robot is not None:
                robot.update(command, dt, args.sim_speed, args.sim_turn)

            if command != last_reported_command:
                print(f"Perintah: {COMMAND_LABELS.get(command, command)}")
                if log_writer is not None:
                    log_writer.writerow(
                        [
                            datetime.now().isoformat(timespec="milliseconds"),
                            command,
                            mode_name,
                            "" if hand_x is None else f"{hand_x:.3f}",
                            "" if target is None or target.finger_count < 0 else target.finger_count,
                            f"{outcome.gate_score:.3f}",
                            "" if target is None or not target.command else target.command,
                            "" if target is None or not target.command else f"{target.command_conf:.3f}",
                            outcome.status,
                            "" if target is None else target.source,
                        ]
                    )
                    log_file.flush()
                last_reported_command = command

            for hand in hands:
                color = (0, 255, 0) if hand.is_target else (255, 0, 255)
                draw_hand(frame, hand, detector.connections, color)

            instant_fps = 1.0 / dt
            fps = instant_fps if fps == 0 else (fps * 0.9 + instant_fps * 0.1)
            previous_time = now
            source = target.source if target is not None else "yolo"
            run_mode = (
                "SIMULASI"
                if args.simulate
                else ("DRY-RUN" if args.dry_run else "SERIAL")
            )
            mode_label = f"{run_mode}/{'MLP' if use_mlp else 'RULES'}"
            draw_hud(
                frame,
                command,
                target,
                fps,
                source,
                args.dry_run,
                args.deadzone,
                mode_label,
                status=outcome.status,
                gate_score=outcome.gate_score,
                command_conf=(
                    target.command_conf if target is not None and use_mlp else None
                ),
            )

            cv2.imshow("Robot YOLO Gate + MediaPipe + MLP", frame)
            if robot is not None:
                cv2.imshow("Robot Virtual", draw_virtual_robot(robot, command, hand_x, target))
            wait_ms = 0 if static_frame is not None and args.max_frames == 0 else 1
            key = cv2.waitKey(wait_ms) & 0xFF
            if key == ord("r") and robot is not None:
                robot.reset()
            if key == ord("q"):
                break
            frame_count += 1
            if args.max_frames > 0 and frame_count >= args.max_frames:
                break
    except KeyboardInterrupt:
        pass
    finally:
        link.close()
        if log_file is not None:
            log_file.close()
        if capture is not None:
            capture.release()
        detector.close()
        cv2.destroyAllWindows()

    return 0


if __name__ == "__main__":
    sys.exit(main())
