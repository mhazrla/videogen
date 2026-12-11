# Laporan Penyelesaian Fase 2: Pengumpul & Filter Aset Publik Domain

- **Status:** SELESAI (Lulus Uji Mandiri)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **T2.1 — Modul Downloader (`src/fetchers/` & `scripts/01a_fetch_assets.py`):**
  - `src/fetchers/base.py`: Header `User-Agent` kustom (`HTTP_USER_AGENT`), jeda sopan `time.sleep(1.0+)`, sanitasi nama file `<sumber>_<id>.<ext>`, serta penyimpanan sidecar `<sumber>_<id>.meta.json` tervalidasi `AssetMetadata`.
  - `src/fetchers/wikimedia.py`: Mengunduh foto Public Domain / CC0 / CC-BY dari Wikimedia Commons (lebar min `1280px`), dilengkapi penanganan `429 Retry-After` dan fallback URL.
  - `src/fetchers/archive.py`: Mencari koleksi `prelinger` di Internet Archive, membatasi sumber MP4 `<= 80 MB`, dan memotong cuplikan `35 detik` langsung via FFmpeg stream-copy (`-c:v copy -an`) tanpa mengunduh film penuh.
  - `src/fetchers/pexels.py` & `src/fetchers/pixabay.py`: Modul opsional jika `PEXELS_API_KEY` atau `PIXABAY_API_KEY` diisi di `.env` (otomatis di-skip jika kosong).
- [x] **T2.2 — Filter & Normalisasi Aset (`scripts/01b_filter_assets.py`):**
  - Mengatur `Image.MAX_IMAGE_PIXELS = None` dan men-downscale foto arsip raksasa ke lebar maksimal `2560px` (`wikimedia_43961824.jpg`: `3840x4774` -> `2560x3183`).
  - Memindahkan aset corrupt, resolusi rendah, rasio ekstrem, atau video dengan `>75%` frame gelap/statis (cek 5 sampel frame via OpenCV) ke `vault/quarantine/`.

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `src/fetchers/base.py` | Utilitas HTTP `User-Agent`, `polite_sleep`, sanitasi ID, dan penulis `.meta.json` |
| `src/fetchers/wikimedia.py` | Pengunduh foto Public Domain / CC0 / CC-BY dari Wikimedia Commons |
| `src/fetchers/archive.py` | Pengunduh & pemotong klip MP4 35 detik dari Internet Archive (`prelinger`) |
| `src/fetchers/pexels.py` | Pengunduh opsional Pexels API (jika `PEXELS_API_KEY` diisi) |
| `src/fetchers/pixabay.py` | Pengunduh opsional Pixabay API (jika `PIXABAY_API_KEY` diisi) |
| `scripts/01a_fetch_assets.py` | Orkestrator pengunduhan aset per episode berdasarkan `brief.json` & `outline.json` |
| `scripts/01b_filter_assets.py` | Validator kualitas media, downscaler Pillow (`2560px`), dan karantina OpenCV |
| `.env.example` | Ditambahkan variabel opsional `PIXABAY_API_KEY=` |
| `reports/report_fase_2.md` | Laporan hasil penyelesaian dan pengujian Fase 2 |

---

## 3. Statistik Aset & Contoh `.meta.json`

### A. Statistik Sumber & Hasil Filter (`ep00_smoke_test`)
- **Total diunduh pada run `01a`:** 28 aset baru (+1 aset cache sebelumnya)
  - **Wikimedia Commons:** 21 foto (20 di `fetch_manifest.json` + 1 dari run awal)
  - **Internet Archive (Prelinger):** 8 klip video MP4 (masing-masing 35 detik)
  - **Pexels & Pixabay:** 0 (API key tidak diisi, di-skip otomatis)
- **Hasil Filter `01b_filter_assets.py`:**
  - **Lolos (`vault/media/`):** **28 aset bersih** (21 foto + 7 klip video)
  - **Dikarantina (`vault/quarantine/`):** **1 aset** (`archive_American1958.mp4`, alasan: `video width too low (320x240 < 480px)`)
  - **Downscale otomatis:** 1 foto (`wikimedia_43961824.jpg`: `3840x4774` -> `2560x3183`)

### B. Contoh Isi `.meta.json` (Lolos Validasi `AssetMetadata`)
`vault/media/wikimedia_3847764.meta.json`:
```json
{
  "filename": "wikimedia_3847764.jpg",
  "media_type": "image",
  "title": "Aldrin Apollo 11 original",
  "source_name": "Wikimedia Commons",
  "creator": "Neil Armstrong",
  "license": "Public domain",
  "url": "https://commons.wikimedia.org/wiki/File:Aldrin_Apollo_11_original.jpg",
  "width": 1920,
  "height": 1932,
  "duration_sec": null,
  "keywords": [
    "Apollo 11 NASA 1969"
  ]
}
```
`vault/media/archive_098945.meta.json`:
```json
{
  "filename": "archive_098945.mp4",
  "media_type": "video",
  "title": "[Home movie: 098945: Michigan scenes and Apollo 10 and Apollo 11 on TV]",
  "source_name": "Internet Archive (Prelinger)",
  "creator": "Prelinger Archives",
  "license": "Public Domain",
  "url": "https://archive.org/details/098945",
  "width": 640,
  "height": 360,
  "duration_sec": 35.0,
  "keywords": [
    "Apollo 11 NASA 1969"
  ]
}
```

---

## 4. Bukti Pengujian & Idempotensi
```text
09:38:36 [INFO] Fetch complete: 28 assets (Wikimedia=20, Prelinger=8, Pexels=0, Pixabay=0).
09:38:44 [WARNING] Quarantined archive_American1958.mp4: video width too low (320x240 < 480px)
09:38:45 [INFO] Downscaled wikimedia_43961824.jpg: 3840x4774 -> 2560x3183
09:38:45 [INFO] Filter complete: 28 passed, 1 quarantined (this run: 29 checked).
```
Uji idempotensi (dijalankan ulang tanpa `--force`):
```text
09:38:52 [INFO] Idempotent skip: fetch_manifest.json already tracks 27 valid assets.
09:38:53 [INFO] Idempotent skip: all 28 media files in vault/media/ already filtered.
```

---

## 5. Kendala / Bug yang Ditemukan & Solusinya
1. **Rate-limit Wikimedia (`429`) & `403` pada beberapa `thumburl`:** Permintaan beruntun tanpa retry atau dengan `thumburl` tertentu terkena 403/429.
   - **Solusi:** Menambahkan header `Referer: https://commons.wikimedia.org/`, mekanisme retry dengan pembacaan header `Retry-After`, serta fallback otomatis dari `thumburl` ke `url` asli.
2. **Timeout FFmpeg saat stream-clip MP4 ratusan MB dari Internet Archive:** Video > 80 MB atau seek `-ss` jauh di awal membuat server Archive timeout.
   - **Solusi:** Membatasi kandidat MP4 hanya file `<= 80 MB`, menggunakan `-rw_timeout 15000000`, dan melakukan stream-copy `-c:v copy -t 35` dari `t=0` (selesai dalam beberapa detik per klip).

---

## 6. Panduan Verifikasi Manual di PowerShell
```powershell
.\.venv\Scripts\Activate.ps1

# Uji idempotensi
python scripts/01a_fetch_assets.py --episode episodes/ep00_smoke_test
python scripts/01b_filter_assets.py --episode episodes/ep00_smoke_test

# Cek isi vault/media/ dan vault/quarantine/
(Get-ChildItem vault/media -File | Where-Object { $_.Extension -ne '.json' -and $_.Name -ne '.gitkeep' }).Count
Get-ChildItem vault/quarantine
```
