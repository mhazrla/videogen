# Aturan Arsitektur & Standar Coding — Automated Documentary Video Pipeline

Dokumen ini adalah kontrak aturan wajib bagi seluruh agen dan pengembang yang bekerja pada repositori `videogen`.

## 1. Standar Skrip CLI (`scripts/`)
Setiap skrip di folder `scripts/` **WAJIB**:
1. Menggunakan `pathlib.Path` untuk seluruh operasi path file dan direktori (bebas bug backslash/slash di Windows).
2. Menerima argumen CLI standar:
   - `--episode <path_folder_episode>` (wajib, menunjuk ke folder episode misalnya `episodes/ep00_smoke_test`)
   - `--force` (opsional, boolean flag untuk memaksa eksekusi ulang meskipun output sudah ada)
3. Bersifat **idempoten**: jika file output utama tahap tersebut sudah ada dan lolos validasi/tidak kosong, lewati proses dengan log informatif kecuali `--force` diberikan.
4. Mencatat log progres yang rapi, informatif, dan terstruktur ke konsol (stdout/stderr) menggunakan `logging` atau format konsisten dengan timestamp/level.

## 2. Pemisahan Tanggung Jawab (`src/` vs `scripts/`)
- Seluruh logika inti, model data, klien API, pembuat overlay, dan pengunduh aset ditempatkan di `src/`:
  - `src/schemas.py`: Kontrak skema Pydantic antar-tahap.
  - `src/llm_client.py`: Abstraksi klien LLM (Gemini API & Ollama lokal).
  - `src/overlay_builder.py`: Generator PNG transparan 1920x1080 via Pillow (Archive Badge, Lower Third, End Credits).
  - `src/fetchers/`: Modul pengunduh aset publik domain (Wikimedia Commons, Internet Archive, Pexels).
- Skrip di `scripts/` hanya bertugas mengorkestrasi I/O per episode, membaca konfigurasi, memanggil modul `src/`, dan menulis artefak tahap tersebut.

## 3. Keamanan & Konfigurasi
- **DILARANG keras** melakukan *hardcode* API key, token, atau kredensial apa pun di dalam kode.
- Seluruh kunci dan pengaturan lingkungan wajib dibaca dari file `.env` menggunakan `python-dotenv` (template tersedia di `.env.example`).
- Parameter kreatif dan metadata episode disimpan di `brief.json` pada masing-masing folder episode.

## 4. Mitigasi Teknis Windows & Media
- Jangan gunakan filter `drawtext` FFmpeg untuk teks overlay agar terhindar dari bug escaping path font di Windows; gunakan PNG transparan dari `Pillow`.
- Selalu set `PIL.Image.MAX_IMAGE_PIXELS = None` saat membuka foto arsip resolusi raksasa dan lakukan *downscale* sebelum pemrosesan berat.
- Gunakan `User-Agent` HTTP kustom yang sopan dan jeda `time.sleep(1.0)` antar-request saat mengakses API publik domain.
- Gunakan FFmpeg `concat` demuxer (`-c copy`) untuk menggabungkan klip beat 1080p 30fps yang sudah seragam spesifikasinya.

## 5. Pengujian & Pelaporan
- Setiap perubahan wajib diuji pada `episodes/ep00_smoke_test`.
- Setiap fase menghasilkan laporan di `reports/report_fase_X.md` dan arsip kode di `reports/deliverable_fase_X.zip` (tanpa `.venv/`, `vault/media/`, `.mp4`, `.wav`, atau `.npz`).
