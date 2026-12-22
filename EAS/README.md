# EAS — Gesture Control

Pipeline kontrol robot:

```text
kamera → YOLO hand-gate → crop → MediaPipe HandLandmarker → MLP gestur → serial ESP32
```

YOLO hanya berfungsi sebagai gate. Jika gate, landmark, atau confidence MLP gagal, perintah langsung `0` (`BERHENTI`).

## Isi Folder

- `hand-controler.py` — runtime utama, argumen CLI, HUD, log CSV, serial/simulasi
- `gesture_mlp.py` — arsitektur MLP, normalisasi landmark, checkpoint
- `hands_labels.py` — mapping kelas HANDS ke command
- `prepare-hands-dataset.py` — konversi HANDS + COCO negatives
- `extract-hand-landmarks.py` — ekstraksi landmark MediaPipe
- `train-gesture-mlp.py` — training dan evaluasi MLP
- `models/` — model final dan metrik
- `firmware/Robot/Robot.ino` — firmware ESP32
- `data/` — dataset mentah dan hasil olahan (tidak disertakan di repo)
- `results/` — hasil training, evaluasi, dan smoke test (tidak disertakan di repo)

> Dataset `data/` dan hasil `results/` tidak disertakan di repositori ini. Model final di `models/` sudah cukup untuk menjalankan runtime.

## Instalasi

Jalankan dari folder ini:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Menjalankan

```bash
# simulasi gambar
python hand-controler.py --simulate \
  --image data/hands_extracted/Subject5/2704_color.png

# simulasi kamera
python hand-controler.py --simulate --camera 0

# robot fisik
python hand-controler.py --serial-port /dev/cu.usbserial-0001
```

Opsi penting:

- `--yolo-conf 0.40` — ambang confidence gate
- `--mlp-conf 0.60` — ambang confidence MLP
- `--mirror` / `--no-mirror` — tukar kiri/kanan untuk kamera cermin
- `--gesture-mode auto|mlp|rules`
- `--max-frames N` — batas frame untuk pengujian gambar statis
- `--log-commands file.csv` — simpan log command

## Data dan Model

Struktur dataset yang digunakan saat pengolahan data:

```text
data/
├── hands_raw/          # dataset HANDS asli
├── hands_extracted/    # gambar RGB hasil ekstraksi
├── coco/               # 500 gambar negatif COCO
├── yolo_hand/          # dataset YOLO hand-gate
└── gesture/            # crop, manifest, landmark .npz
```

Model default:

- `models/hand_gate.pt` — YOLO gate kustom
- `models/hand_landmarker.task` — MediaPipe
- `models/gesture_mlp.pt` — MLP gestur

Metrik:

- `models/hand_gate_metrics.json`
- `models/gesture_mlp.json`

## Training Ulang

Siapkan dataset HANDS dan COCO di dalam `data/` terlebih dahulu, lalu jalankan dari folder `EAS`:

```bash
# 1. bangun dataset
python prepare-hands-dataset.py \
  --images-root data/hands_extracted/images \
  --annotations data/hands_extracted/annotations \
  --coco-images data/coco/images \
  --coco-annotations data/coco/annotations/instances_val2017.json \
  --max-negatives 500 --profile full --overwrite

# 2. ekstrak landmark
python extract-hand-landmarks.py

# 3. training MLP
python train-gesture-mlp.py \
  --val-subjects Subject4 --test-subjects Subject5
```

Training YOLO gate memakai `data/yolo_hand/hand.yaml` dan inisialisasi `models/hand_yolov8n.pt`. Hasil training final ada di `results/hand_gate_train/` (tidak disertakan di repo).
