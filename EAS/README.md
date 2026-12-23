# EAS — Gesture Control Robot

Pipeline kendali robot berbasis gestur tangan:

```text
kamera → YOLO hand-gate → crop → MediaPipe HandLandmarker → MLP gestur → serial ESP32
```

YOLO hanya bertugas sebagai *gate* (penyaring awal). Jika gate, landmark, atau
confidence MLP gagal, sistem mengirim perintah `0` (`BERHENTI`).

---

## Video Presentasi dan Demo

| Video | Isi | Tautan |
|---|---|---|
| `Video Presentasi.mp4` | Presentasi metode dan hasil penelitian | [Buka video presentasi](https://drive.google.com/file/d/1B6BhiiCX_h5JnbKF5UmrmLr9M1BuBC-I/view) |
| `Video Demo Robot.MOV` | Demonstrasi kendali gerak robot | [Buka video demo robot](https://drive.google.com/file/d/1TfrxYVb05teGiehGcNatEU0PzDqEpNth/view) |

Kedua video juga tersedia dalam satu folder Google Drive:
[Robotika — Google Drive](https://drive.google.com/drive/folders/1Rjfx5J0zrQMh5jrdZl0fbQX7uPZ6QkUa?usp=drive_link).

---

## Struktur Folder

```text
EAS/
├── README.md
├── hand-controler.py            # runtime utama, CLI, HUD, log CSV, serial/simulasi
├── gesture_mlp.py               # arsitektur MLP, normalisasi landmark, checkpoint
├── hands_labels.py              # mapping kelas HANDS ke perintah
├── prepare-hands-dataset.py     # konversi HANDS + 500 negatif COCO
├── extract-hand-landmarks.py    # ekstraksi 21 landmark dengan MediaPipe
├── train-gesture-mlp.py         # training dan evaluasi MLP
├── requirements.txt
├── firmware/
│   └── Robot/
│       └── Robot.ino            # firmware ESP32
├── models/
│   ├── hand_gate.pt             # YOLO hand-gate kustom
│   ├── hand_yolov8n.pt          # bobot awal pelatihan hand-gate
│   ├── hand_landmarker.task     # model MediaPipe HandLandmarker
│   ├── gesture_mlp.pt           # checkpoint MLP gestur
│   ├── hand_gate_metrics.json
│   └── gesture_mlp.json
└── paper/
    └── Klasifikasi Gestur Tangan Menggunakan YOLO Hand-Gate, MediaPipe, dan MLP.pdf
```

Folder `data/` dan `results/` tidak disertakan dalam repositori karena ukurannya
besar dan sudah masuk `.gitignore`. Model final di `models/` cukup untuk
menjalankan runtime. Detail paper tersedia di
[PDF paper](paper/Klasifikasi%20Gestur%20Tangan%20Menggunakan%20YOLO%20Hand-Gate%2C%20MediaPipe%2C%20dan%20MLP.pdf).

---

## Instalasi

Jalankan dari folder `EAS`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## Cara Pakai

Pastikan virtualenv aktif dan jalankan perintah dari folder `EAS`.

### Simulasi

```bash
# simulasi dengan gambar statis (memerlukan dataset lokal)
python hand-controler.py --simulate \
  --image data/hands_extracted/Subject5/2704_color.png

# simulasi kamera dengan robot virtual
python hand-controler.py --simulate --camera 0
```

Pada mode simulasi, robot akan ditampilkan secara virtual, tekan `r` untuk
mereset posisi robot dan `q` untuk keluar.

### Robot Fisik

```bash
# opsional: tampilkan port serial yang tersedia
python hand-controler.py --list-ports

# kendalikan robot melalui ESP32
python hand-controler.py --serial-port /dev/cu.usbserial-0001
```

Sesuaikan path port serial dengan perangkat yang terdeteksi. Gunakan
`--dry-run` jika ingin menguji alur tanpa membuka komunikasi serial.

> Jangan gunakan `--simulate` atau `--dry-run` saat menguji motor robot fisik.

### Mapping Perintah

| ID | Perintah |
|:---:|---|
| 0 | BERHENTI |
| 1 | MAJU |
| 2 | KIRI |
| 3 | KANAN |
| 4 | MUNDUR |

### Opsi Penting

| Opsi | Default | Keterangan |
|---|---|---|
| `--yolo-conf` | `0.40` | Ambang confidence gate YOLO |
| `--mlp-conf` | `0.60` | Ambang confidence klasifikasi MLP |
| `--gesture-mode` | `auto` | `auto` memakai MLP jika checkpoint tersedia; pilihan lain: `mlp`, `rules` |
| `--mirror` / `--no-mirror` | aktif | Menukar kiri–kanan untuk kamera cermin |
| `--camera` | `0` | Indeks kamera |
| `--max-frames` | `0` | Batas jumlah frame; `0` berarti tanpa batas |
| `--log-commands` | — | Menyimpan log perintah ke file CSV |
| `--dry-run` | nonaktif | Menjalankan alur tanpa komunikasi serial |
| `--serial-port` | deteksi otomatis | Port serial ESP32 |
| `--simulate` | nonaktif | Menjalankan robot virtual tanpa serial |

---

## Model

| File | Fungsi |
|---|---|
| `models/hand_gate.pt` | YOLOv8n hand-gate kustom untuk mendeteksi area tangan dan menyaring gambar negatif |
| `models/hand_yolov8n.pt` | Bobot awal YOLOv8n satu kelas `hand` untuk melatih `hand_gate.pt` |
| `models/hand_landmarker.task` | Model MediaPipe HandLandmarker untuk 21 landmark tangan |
| `models/gesture_mlp.pt` | MLP `63–128–64–5` untuk lima kelas perintah |
| `models/hand_gate_metrics.json` | Metrik evaluasi gate kustom |
| `models/gesture_mlp.json` | Metrik, classification report, dan confusion matrix MLP |

---

## Dataset dan Sumber Data

Dataset asli tidak didistribusikan di repositori ini. Unduh dari sumber resmi
berikut:

| Dataset | Sumber resmi | Pemakaian dalam proyek |
|---|---|---|
| **HANDS** | [Mendeley Data](https://data.mendeley.com/datasets/ndrczc35bt/1) · [DOI dataset](https://doi.org/10.17632/ndrczc35bt.1) · [Artikel Data in Brief](https://doi.org/10.1016/j.dib.2021.106791) | 12.000 frame RGB-D dari 5 subjek dan 29 kelas; proyek memakai citra RGB dan 10 kelas gestur yang dipetakan ke 5 perintah |
| **COCO val 2017** | [Unduhan resmi COCO](https://cocodataset.org/#download) | Mengambil 500 gambar tanpa anotasi `person` sebagai contoh negatif gate; memakai `val2017.zip` dan `annotations_trainval2017.zip` (`instances_val2017.json`) |

Ringkasan dataset yang dipakai:

- Gate: 2.400 gambar HANDS + 500 gambar negatif COCO.
- Pembagian gate: 1.804 latih, 542 validasi, dan 554 uji.
- Dataset MLP: 2.500 crop nominal; 2.490 berhasil menghasilkan landmark valid.
- Pembagian subjek: Subject1–Subject3 latih, Subject4 validasi, Subject5 uji.
- Data negatif COCO bukan kelas tambahan pada MLP, melainkan contoh "bukan tangan" untuk gate.

Struktur folder data yang diharapkan saat pengolahan:

```text
data/
├── hands_raw/           # dataset HANDS asli hasil unduhan
├── hands_extracted/     # citra RGB dan anotasi HANDS yang sudah diekstrak
│   ├── images/
│   └── annotations/
├── coco/
│   ├── images/          # gambar COCO val 2017 yang digunakan
│   └── annotations/
│       └── instances_val2017.json
├── yolo_hand/           # dataset training YOLO hand-gate
└── gesture/             # crop, manifest, dan vektor landmark .npz
```

---

## Training Ulang

Setelah dataset HANDS dan COCO disiapkan di dalam `data/`, jalankan dari folder
`EAS`:

```bash
# 1. bangun dataset gate dan crop gestur
python prepare-hands-dataset.py \
  --images-root data/hands_extracted/images \
  --annotations data/hands_extracted/annotations \
  --coco-images data/coco/images \
  --coco-annotations data/coco/annotations/instances_val2017.json \
  --max-negatives 500 --profile full --overwrite

# 2. ekstrak landmark MediaPipe
python extract-hand-landmarks.py

# 3. latih MLP gestur
python train-gesture-mlp.py \
  --val-subjects Subject4 --test-subjects Subject5
```

Training YOLO gate memakai `data/yolo_hand/hand.yaml` dan bobot awal
`models/hand_yolov8n.pt`. Hasil training lengkap disimpan di folder `results/`
dan tidak disertakan dalam repositori ini.
