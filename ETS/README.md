# ETS — Kontrol PID & OTA ESP32

Eksperimen Tengah Semester mata kuliah Robotika: lima modul kontrol kecepatan
motor DC berbasis PID pada kit **iMCLab**, mulai dari kendali *onboard* di
ESP32, kendali dari Python, integrasi dashboard IoT Blynk, hingga pembaruan
firmware *Over-The-Air* (OTA) melalui WiFi dan cloud.

---

## Struktur Folder

```text
ETS/
├── basic arduino - PID arduino/              # Modul 1
│   └── pid_arduino/pid_arduino.ino
├── python arduino - PID python/              # Modul 2
│   ├── pid_python.py
│   ├── imclab.py
│   └── imclab_arduino_python/
│       └── imclab_arduino_python.ino
├── blynk arduino - PID blynk/                # Modul 3
│   ├── iot-pid-python.ipynb
│   ├── imclab_python_testing.ipynb
│   ├── imclab.py
│   └── imclab_arduino_python/
│       └── imclab_arduino_python.ino
├── basic arduino OTA - blink on:off LED/     # Modul 4
│   └── OTA-Blink.ino
├── arduino OTA - Blynk/                      # Modul 5
│   ├── OTA-Blynk.ino
│   ├── Settings.h
│   └── (header pendukung Blynk.Edgent)
├── dokumentasi/                              # Tangkapan layar & foto alat
└── laporan/                                  # Laporan tiap modul (.md)
```

Folder header pendukung Modul 5: `BlynkEdgent.h`, `BlynkState.h`,
`ConfigMode.h`, `ConfigStore.h`, `Console.h`, `Indicator.h`, `OTA.h`,
`ResetButton.h`, dan `Settings.h`.

---

## Daftar Modul

| Modul | Topik | Firmware / Script | Laporan |
|:---:|---|---|---|
| 1 | PID *onboard* di ESP32 (tanpa komputer) | [`pid_arduino.ino`](basic%20arduino%20-%20PID%20arduino/pid_arduino/pid_arduino.ino) | [Modul 1](laporan/modul1_pid_arduino.md) |
| 2 | PID di Python + GUI Tkinter/Matplotlib | [`pid_python.py`](python%20arduino%20-%20PID%20python/pid_python.py) | [Modul 2](laporan/modul2_pid_python.md) |
| 3 | PID Python + dashboard IoT Blynk | [`iot-pid-python.ipynb`](blynk%20arduino%20-%20PID%20blynk/iot-pid-python.ipynb) | [Modul 3](laporan/modul3_pid_blynk.md) |
| 4 | OTA firmware via WiFi (ArduinoOTA) | [`OTA-Blink.ino`](basic%20arduino%20OTA%20-%20blink%20on:off%20LED/OTA-Blink.ino) | [Modul 4](laporan/modul4_ota_blink.md) |
| 5 | OTA cloud + provisioning (Blynk.Edgent/Blynk.Air) | [`OTA-Blynk.ino`](arduino%20OTA%20-%20Blynk/OTA-Blynk.ino) | [Modul 5](laporan/modul5_ota_blynk.md) |

Dokumentasi gambar dan tangkapan layar tersedia di folder
[`dokumentasi/`](dokumentasi/).

---

## Hardware & Pin Mapping

Kit **iMCLab** (Internet-Based Motor Control Lab): ESP32 + driver motor L298N +
motor DC + encoder piringan 2 lubang + LED indikator.

| Fungsi | GPIO | Catatan |
|---|---|---|
| Motor IN1 | 27 | Arah putaran |
| Motor IN2 | 26 | Arah putaran |
| Motor EN (PWM) | 12 | `ledcWrite`, 30 kHz, 8-bit |
| Encoder | 13 | Interrupt `RISING`, 2 lubang/piringan |
| LED onboard | 2 | Indikator / blink demo |

- Modul 1, 2, 3: PID dihitung di luar motor (onboard/Python), PWM channel 1.
- Modul 5: motor memakai LEDC channel 8, LED indikator Edgent channel 1
  (dipisahkan agar tidak konflik).

---

## Software Stack

| Komponen | Versi / Keterangan |
|---|---|
| Arduino IDE | 2.3.6 |
| ESP32 core | 2.0.11 |
| Library Blynk | **1.3.2** (wajib, untuk Blynk.Edgent) |
| Python | 3.13 |
| Library Python | `pyserial`, `numpy`, `matplotlib`, `tkinter`, `BlynkLib` |
| Notebook | Jupyter (VS Code) |
| Toolchain OTA | `ArduinoOTA`, `Blynk.Edgent`, `Blynk.Air` |

---

## Cara Pakai

Semua perintah di bawah dijalankan dari folder `ETS`.

### 1. Firmware Arduino

1. Buka file `.ino` di Arduino IDE. Pastikan nama folder sketsa sama dengan
   nama file `.ino`; untuk Modul 5, salin seluruh header pendukung bersama
   `OTA-Blynk.ino` ke folder sketsa tersebut.
2. Pilih board:
   - Modul 1 & 4: `DOIT ESP32 DEVKIT V1` (pada unggah OTA via network, board
     dapat terbaca sebagai `ESP32 Dev Module`).
   - Modul 5: `ESP32 Dev Module` dengan partition
     **Minimal SPIFFS (1.9MB APP with OTA)**.
3. Set baud Serial Monitor `115200`, lalu **Upload**.
4. Modul 4 & 5: setelah upload pertama via USB, pembaruan berikutnya dapat
   dilakukan via WiFi (ArduinoOTA) atau Blynk.Air.
5. Sebelum upload, ganti kredensial WiFi dan token Blynk pada source dengan
   milik sendiri. Jangan menyimpan kredensial asli di repositori publik.

#### Modul 4 — OTA WiFi

Upload awal `OTA-Blink.ino` melalui USB. Setelah terhubung ke WiFi, ESP32
membuka port OTA dan dapat muncul sebagai *network port* (hostname
`esp32-ota`) di Arduino IDE. Pilih port tersebut untuk upload berikutnya.

#### Modul 5 — OTA Blynk

Upload `OTA-Blynk.ino` melalui USB, lalu ikuti proses provisioning WiFi
melalui Serial Monitor/template Blynk.Edgent. Setelah perangkat terhubung ke
Blynk.Console, firmware baru dapat dikirim melalui **Blynk.Air** tanpa kabel.

### 2. PID Python (Modul 2)

```bash
cd "python arduino - PID python"
python3 -m venv .venv
source .venv/bin/activate
pip install numpy matplotlib pyserial
python pid_python.py
```

Port ESP32 dideteksi otomatis melalui USB VID/PID (`10C4:EA60`, `1A86:55D4`,
`1A86:7523`, `16D0:0613`, `2341:8036`) pada baud 115200. Firmware pasangannya
ada di `imclab_arduino_python/imclab_arduino_python.ino` dan perlu di-upload
lebih dulu.

### 3. Notebook Blynk (Modul 3)

1. Upload firmware `blynk arduino - PID blynk/imclab_arduino_python/imclab_arduino_python.ino`
   ke ESP32.
2. Buat template & device di [Blynk.Console](https://blynk.cloud), lalu salin
   **Auth Token**.
3. Pastikan dependensi Python (`BlynkLib`, `numpy`) terpasang, lalu buka
   `blynk arduino - PID blynk/iot-pid-python.ipynb`.
4. Isi token Blynk dengan token milik sendiri dan jalankan **Run All**.
5. Kontrol setpoint/Kp/Ki/Kd dari aplikasi Blynk atau dashboard web.

Notebook `imclab_python_testing.ipynb` dapat dipakai untuk menguji koneksi
dasar dan mengatur LED sebelum menjalankan loop PID.

### 4. Membaca Laporan

Buka file `.md` di `laporan/`, lalu `Cmd+Shift+V` di VS Code (Markdown
Preview). Untuk merender diagram Mermaid, pasang ekstensi **Markdown Preview
Mermaid Support**.

---

## Author

**Ayudya Aldi Setiawan** — [github.com/aldistywn](https://github.com/aldistywn)

Repositori: [github.com/aldistywn/robotika](https://github.com/aldistywn/robotika)
