# Robotika — EAS Gesture Control & ETS ESP32 PID/OTA

![ESP32](https://img.shields.io/badge/ESP32-DevKit-red)
![Arduino](https://img.shields.io/badge/Arduino-IDE%202.3.6-00979D)
![Python](https://img.shields.io/badge/Python-3.13-3776AB)
![Blynk](https://img.shields.io/badge/Blynk-IoT-23C48E)
![Jupyter](https://img.shields.io/badge/Jupyter-Notebook-F37626)

Repositori praktikum mata kuliah Robotika yang mencakup dua tahap:

- **EAS — Gesture Control Robot:** kendali gerak robot melalui gestur tangan
  menggunakan YOLO hand-gate, MediaPipe HandLandmarker, MLP, dan ESP32.
- **ETS — Kontrol PID & OTA ESP32:** lima modul kontrol kecepatan motor DC
  berbasis PID pada kit iMCLab, dashboard IoT Blynk, serta pembaruan firmware
  *Over-The-Air* melalui WiFi dan cloud.

---

## Struktur Repo

```text
robotika/
├── EAS/                                  # Eksperimen Akhir Semester
│   ├── README.md
│   ├── hand-controler.py                # runtime utama
│   ├── gesture_mlp.py
│   ├── hands_labels.py
│   ├── prepare-hands-dataset.py
│   ├── extract-hand-landmarks.py
│   ├── train-gesture-mlp.py
│   ├── requirements.txt
│   ├── firmware/Robot/Robot.ino
│   ├── models/                          # model gate, landmark, dan MLP
│   └── paper/                           # PDF laporan EAS
├── ETS/                                  # Eksperimen Tengah Semester
│   ├── README.md
│   ├── basic arduino - PID arduino/
│   ├── python arduino - PID python/
│   ├── blynk arduino - PID blynk/
│   ├── basic arduino OTA - blink on:off LED/
│   ├── arduino OTA - Blynk/
│   ├── dokumentasi/
│   └── laporan/
└── README.md
```

---

## Tahap Praktikum

| Tahap | Fokus | Dokumentasi |
|---|---|---|
| **EAS** | Kamera → YOLO hand-gate → MediaPipe → MLP → serial ESP32; pengenalan gestur untuk menggerakkan robot | [README EAS](EAS/README.md) · [PDF paper](EAS/paper/Klasifikasi%20Gestur%20Tangan%20Menggunakan%20YOLO%20Hand-Gate%2C%20MediaPipe%2C%20dan%20MLP.pdf) |
| **ETS** | PID *onboard*, PID Python, Blynk IoT, OTA WiFi (ArduinoOTA), dan OTA Blynk.Edgent | [README ETS](ETS/README.md) · [Laporan modul](ETS/laporan/) |

---

## Video Presentasi dan Demo

| Video | Isi | Tautan |
|---|---|---|
| `Video Presentasi.mp4` | Presentasi metode dan hasil EAS | [Buka video presentasi](https://drive.google.com/file/d/1B6BhiiCX_h5JnbKF5UmrmLr9M1BuBC-I/view) |
| `Video Demo Robot.MOV` | Demonstrasi kendali gerak robot | [Buka video demo robot](https://drive.google.com/file/d/1TfrxYVb05teGiehGcNatEU0PzDqEpNth/view) |

Folder Google Drive:
[Robotika — video presentasi dan demo](https://drive.google.com/drive/folders/1Rjfx5J0zrQMh5jrdZl0fbQX7uPZ6QkUa?usp=drive_link).

---

## Dataset dan Sumber Data

Dataset asli tidak disertakan di repositori. Rincian pemakaian ada di
[README EAS](EAS/README.md#dataset-dan-sumber-data).

| Dataset | Sumber resmi | Pemakaian |
|---|---|---|
| **HANDS** | [Mendeley Data](https://data.mendeley.com/datasets/ndrczc35bt/1) · [DOI dataset](https://doi.org/10.17632/ndrczc35bt.1) · [Artikel Data in Brief](https://doi.org/10.1016/j.dib.2021.106791) | 12.000 frame RGB-D dari 5 subjek; dipakai 10 kelas gestur yang dipetakan ke 5 perintah robot |
| **COCO val 2017** | [Halaman unduhan resmi](https://cocodataset.org/#download) | 500 gambar tanpa anotasi `person` sebagai contoh negatif gate YOLO |

---

## Mulai Cepat

Panduan lengkap instalasi, opsi CLI, training ulang, hardware, dan cara menjalankan
setiap modul tersedia di [README EAS](EAS/README.md) dan
[README ETS](ETS/README.md).

### EAS — Simulasi

```bash
cd EAS
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python hand-controler.py --simulate --camera 0
```

Untuk robot fisik, gunakan `--serial-port` (cek dengan `--list-ports`); jangan
memakai `--simulate` atau `--dry-run` saat menguji motor. Perintah berhenti
dengan tombol `q`.

### ETS — PID Python

```bash
cd "ETS/python arduino - PID python"
python3 -m venv .venv
source .venv/bin/activate
pip install numpy matplotlib pyserial
python pid_python.py
```

Modul Arduino, Blynk, dan OTA memerlukan pengaturan board serta upload firmware
sesuai [README ETS](ETS/README.md).

---

## Author

**Ayudya Aldi Setiawan** — [github.com/aldistywn](https://github.com/aldistywn)

Repositori: [github.com/aldistywn/robotika](https://github.com/aldistywn/robotika)
