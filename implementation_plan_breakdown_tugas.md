# Implementation Plan: Automated Documentary Video Pipeline (Zero-Subscription)

Dokumen ini merupakan panduan arsitektur, daftar kebutuhan, dan rincian tugas bertahap (*task breakdown*) untuk membangun sistem produksi video dokumenter otomatis berbasis Python dan PowerShell.

* **Prinsip Utama:** Google Antigravity hanya digunakan pada fase *build* & *debugging*. Setelah sistem selesai, seluruh produksi harian dijalankan 100% lokal melalui Windows PowerShell tanpa memakan kuota AI berbayar.
* **Input Manual:** Satu file konfigurasi per episode (`brief.json`).
* **Output Akhir:** Video dokumenter 1080p 30fps (`final_output.mp4`) lengkap dengan narasi AI, Voice-Over, Subtitle, kurasi visual publik domain otomatis, *archive badge*, *lower third*, BGM, dan *end credits*.

---

## 1. Daftar Kebutuhan (*Prerequisites*)

### A. Software & Runtime (Windows)
- [ ] **Python 3.11 (64-bit):** Direkomendasikan 3.10 atau 3.11 agar seluruh paket AI lokal stabil.
- [ ] **FFmpeg & FFprobe (Full Build):** Wajib terdaftar di System `PATH` (verifikasi via `ffmpeg -version` dan `ffprobe -version`).
- [ ] **Git & Windows PowerShell:** Untuk manajemen versi kode dan orkestrasi eksekusi harian.
- [ ] **Google Antigravity IDE:** Digunakan untuk membangun dan memperbaiki skrip secara bertahap.
- [ ] **Ollama (Opsional):** Jika ingin memindahkan pembuatan naskah (`narasi.txt`) 100% offline.

### B. Akun & API Key Gratis (disimpan di `.env`)
- [ ] **Google AI Studio (`GEMINI_API_KEY`):** *Free tier* untuk generasi outline dan naskah.
- [ ] **Pexels API (`PEXELS_API_KEY`):** Gratis (opsional, sebagai cadangan stok visual).
- [ ] **Wikimedia Commons & Internet Archive:** Tanpa API key, wajib menyertakan HTTP header `User-Agent` yang valid.

### C. Paket Python Utama (`requirements.txt`)
| Kategori | Library | Fungsi |
| :--- | :--- | :--- |
| **Narasi & Validasi** | `google-genai`, `pydantic`, `python-dotenv` | Panggilan LLM gratis, validasi kontrak data JSON, manajemen `.env`. |
| **Voice-Over & Subtitle** | `edge-tts`, `faster-whisper`, `pysrt` | Generate audio neural gratis dan transkripsi timestamp presisi. |
| **Kurasi Visual Lokal** | `torch`, `torchvision`, `open-clip-torch`, `numpy` | Pencocokan teks-ke-visual offline (`ViT-B-32`) dan cache `.npz`. |
| **Pengolahan Media** | `Pillow`, `opencv-python`, `tqdm` | Render overlay PNG (badge/lower third), deteksi frame gelap/statis, progress bar. |
| **Pengunduh Aset** | `requests`, `yt-dlp` | Mengunduh foto/video publik domain beserta metadata sumbernya. |

### D. Aset Statis Awal (`assets/`)
- [ ] **Font Bebas Lisensi Komersial (`.ttf`):** 1 font *serif/display* (judul bab) dan 1 font *sans-serif/monospace* (*archive badge*).
- [ ] **Musik Latar (`assets/bgm/`):** 3–5 file audio ambient/dokumenter bebas royalti (CC0 / YouTube Audio Library).
- [ ] **Overlay Vignette (Opsional):** PNG transparan `1920x1080` untuk menyatukan nuansa visual.

### E. Spesifikasi Hardware Minimal
- **RAM:** Minimal **16 GB** (untuk memuat OpenCLIP, `faster-whisper`, dan pemrosesan gambar resolusi tinggi).
- **Penyimpanan:** Minimal **30–50 GB SSD kosong** (model lokal ~3 GB + bank aset `vault/` + klip sementara `work/`).
- **CPU / GPU:** CPU 4+ core cukup untuk MVP (Ken Burns + `faster-whisper` `int8`). GPU NVIDIA (VRAM 6 GB+) opsional untuk akselerasi `h264_nvenc` dan 2.5D Parallax.

---

## 2. Arsitektur Folder Proyek

```text
docu-pipeline/
├── .agents/
│   └── rules.md                  # Aturan coding & standar pelaporan untuk Antigravity
├── .env                          # API key gratis (tidak di-commit ke Git)
├── .env.example                  # Template konfigurasi environment
├── requirements.txt              # Daftar dependensi Python
├── run_episode.ps1               # Skrip utama PowerShell (eksekusi nol kuota AI)
├── reports/                      # Folder wajib laporan hasil tiap fase (.md & .zip)
├── assets/
│   ├── fonts/                    # Font .ttf untuk overlay
│   └── bgm/                      # Musik latar bebas royalti
├── vault/
│   ├── media/                    # Bank foto & video publik domain + .meta.json
│   ├── quarantine/               # Aset rusak/resolusi rendah hasil filter
│   ├── clip_cache.npz            # Cache embedding OpenCLIP
│   └── usage_history.json        # Riwayat pemakaian aset (Anti-Repeat 5 episode)
├── src/
│   ├── schemas.py                # Kontrak data Pydantic antar-tahap
│   ├── llm_client.py             # Abstraksi Gemini API / Ollama
│   ├── overlay_builder.py        # Generator PNG badge, lower third, & credits via Pillow
│   └── fetchers/                 # Modul downloader (wikimedia, archive, pexels)
├── scripts/
│   ├── 00a_generate_script.py    # brief.json -> outline.json -> narasi.txt
│   ├── 00b_generate_vo.py        # narasi.txt -> vo.wav (normalisasi -14 LUFS)
│   ├── 00c_generate_srt.py       # vo.wav -> narasi.srt (faster-whisper)
│   ├── 01a_fetch_assets.py       # Unduh media + metadata sumber ke vault/media/
│   ├── 01b_filter_assets.py      # Filter file corrupt, downscale raksasa, buang frame blank
│   ├── 02_visual_matcher.py      # OpenCLIP + Anti-Repeat -> visual_plan.json + preview HTML
│   ├── 03_compose_beats.py       # Render 1080p per beat + Ken Burns + Archive Badge
│   └── 04_assemble_video.py      # Gabung beat + VO + BGM + Lower Third + End Credits
└── episodes/
    └── ep00_smoke_test/          # Episode uji 2 menit untuk verifikasi pipeline
        ├── brief.json            # Satu-satunya input manual
        ├── outline.json
        ├── narasi.txt
        ├── vo.wav
        ├── narasi.srt
        ├── visual_plan.json
        ├── work/                 # Klip sementara (beat_001.mp4, ...) & storyboard_preview.html
        └── final_output.mp4      # Video final 1080p
```

---

## 3. Breakdown Tugas Detail per Fase

### Fase 0: Pondasi Proyek & Kontrak Skema (Estimasi: 1 Hari)
**Tujuan:** Menyiapkan struktur proyek, lingkungan Python, aturan agen, dan kontrak data agar semua skrip saling terhubung tanpa error format.

- [ ] **T0.1 — Verifikasi Sistem:** Pastikan Python 3.11 dan FFmpeg/FFprobe berjalan di PowerShell.
- [ ] **T0.2 — Struktur & Virtual Env:** Buat seluruh direktori sesuai arsitektur, inisialisasi Git, buat `.venv`, dan pasang dependensi dari `requirements.txt`.
- [ ] **T0.3 — Aturan Agen (`.agents/rules.md`):** Tetapkan aturan:
  - Semua skrip menerima CLI `--episode <path>` dan flag `--force`.
  - Bersifat *idempoten* (lewati jika output sudah ada dan valid).
  - Wajib menggunakan `pathlib.Path` (aman di Windows).
  - Pisahkan konfigurasi ke `.env` dan `brief.json`.
- [ ] **T0.4 — Kontrak Skema (`src/schemas.py`):** Buat model `pydantic` untuk `BriefConfig`, `OutlineData`, `AssetMetadata`, `VisualBeat`, dan `UsageHistory`.
- [ ] **T0.5 — Episode Uji Mini:** Buat `episodes/ep00_smoke_test/brief.json` berdurasi 2 menit untuk pengujian cepat di Fase 1–4.
- **Kriteria Selesai:** `.venv` aktif, paket terpasang, dan `brief.json` lolos validasi `src/schemas.py`.

---

### Fase 1: Pipeline Konten — Narasi, VO, & Subtitle (Estimasi: 2 Hari)
**Tujuan:** Mengubah `brief.json` menjadi `narasi.txt`, `vo.wav`, dan `narasi.srt` secara otomatis.

- [ ] **T1.1 — Abstraksi LLM (`src/llm_client.py`):** Dukung Gemini API (*free tier*) dengan opsi fallback ke Ollama lokal melalui `LLM_PROVIDER` di `.env`.
- [ ] **T1.2 — Generator Naskah (`scripts/00a_generate_script.py`):**
  - Langkah 1: Generate `outline.json` (pembagian bab sesuai `target_duration_minutes` dengan asumsi ~140 kata/menit + 3–5 `visual_keywords` per bab).
  - Langkah 2: Generate isi naskah per bab secara berurutan (membawa ringkasan bab sebelumnya agar kronologi nyambung).
  - Bersihkan karakter markdown (`#`, `*`, `[pause]`) dan larang frasa klise AI. Output: `narasi.txt`.
- [ ] **T1.3 — Generator Voice-Over (`scripts/00b_generate_vo.py`):**
  - Pecah `narasi.txt` per paragraf (maksimal ~1.500 karakter) dan render via `edge-tts` dengan mekanisme *retry*.
  - Gabungkan dengan jeda hening natural (`0.5` detik antar paragraf, `1.2` detik antar bab).
  - Normalisasi loudness via FFmpeg (`loudnorm=I=-14:TP=-1.5:LRA=11`) menjadi `vo.wav`.
- [ ] **T1.4 — Generator Subtitle (`scripts/00c_generate_srt.py`):**
  - Transkripsi `vo.wav` menggunakan `faster-whisper` (`small`/`base`, `int8` di CPU atau otomatis `cuda`).
  - Susun `narasi.srt` dengan panjang 8–12 kata per blok.
- **Kriteria Selesai:** `ep00_smoke_test` menghasilkan naskah 250–300 kata, audio jernih tanpa potongan kasar, dan subtitle presisi.

---

### Fase 2: Pengumpul & Filter Aset Publik Domain (Estimasi: 2 Hari)
**Tujuan:** Membangun bank aset lokal (`vault/media/`) yang legal, bersih, dan lengkap metadatanya.

- [ ] **T2.1 — Modul Downloader (`src/fetchers/` & `scripts/01a_fetch_assets.py`):**
  - Baca `visual_keywords` dari `outline.json` dan `search_era_keywords` dari `brief.json`.
  - **Wikimedia Commons:** Unduh foto Public Domain / CC0 / CC-BY (lebar min `1280px`).
  - **Internet Archive (Prelinger):** Cari koleksi `prelinger` MP4; batasi ukuran (maks 80 MB) atau ambil cuplikan 30–60 detik via FFmpeg agar hemat kuota & disk.
  - **Pexels API:** Opsional jika `PEXELS_API_KEY` tersedia.
  - Simpan metadata sumber (`title`, `source_name`, `creator`, `license`, `url`) ke `<nama_file>.meta.json`.
  - Terapkan `time.sleep(1.0)` dan header `User-Agent` kustom.
- [ ] **T2.2 — Filter & Normalisasi Aset (`scripts/01b_filter_assets.py`):**
  - Set `PIL.Image.MAX_IMAGE_PIXELS = None` dan *downscale* foto arsip raksasa ke lebar maksimal `2560px`.
  - Pindahkan ke `vault/quarantine/` jika file corrupt, resolusi `< 800px`, rasio ekstrem, atau video memiliki `> 75%` frame hitam/statis (cek sampel 5 frame via OpenCV).
- **Kriteria Selesai:** Minimal 30 aset bersih di `vault/media/` lengkap dengan file `.meta.json` yang valid.

---

### Fase 3: Semantic Visual Matcher & Pacing Director (Estimasi: 2 Hari)
**Tujuan:** Mencocokkan tiap segmen narasi dengan aset paling relevan secara offline menggunakan OpenCLIP.

- [ ] **T3.1 — Segmentasi *Beat*:** Kelompokkan `narasi.srt` menjadi segmen visual (*beats*) berdurasi **4–8 detik** mengikuti tanda baca akhir kalimat.
- [ ] **T3.2 — Indeksasi OpenCLIP + Cache:** Muat `open-clip-torch` (`ViT-B-32`, `laion2b_s34b_b79k`). Ekstrak embedding foto (1 vektor) dan video (3 *keyframe* di 20%, 50%, 80%) hanya untuk file baru, lalu simpan ke `vault/clip_cache.npz`.
- [ ] **T3.3 — Matching & Guardrail (`scripts/02_visual_matcher.py`):**
  - Hitung *cosine similarity* antara teks beat (diperkaya konteks era) dan kandidat media.
  - Terapkan **Anti-Repeat 5 Episode** (via `vault/usage_history.json`) dan **Intra-Episode Dedupe** (tanpa foto berulang dalam satu episode).
  - Aturan ritme: hindari > 3 foto berturut-turut jika klip video relevan tersedia.
  - Simpan `visual_plan.json` dan `pacing_report.txt`.
- [ ] **T3.4 — Preview Storyboard HTML:** Generate `work/storyboard_preview.html` berisi tabel thumbnail + teks narasi tiap beat untuk pengecekan cepat di browser sebelum render.
- **Kriteria Selesai:** Total durasi beat persis sama dengan `vo.wav`, nol duplikasi, dan re-run memakai cache selesai dalam hitungan detik.

---

### Fase 4: Renderer Klip 1080p & Perakitan Video Final (Estimasi: 3 Hari)
**Tujuan:** Merender seluruh beat menjadi klip 1080p dan merakitnya menjadi video dokumenter utuh.

- [ ] **T4.1 — Generator Overlay PNG (`src/overlay_builder.py`):** Render *Archive Source Badge*, *Chapter Lower Third*, dan *End Credits* menjadi PNG transparan `1920x1080` menggunakan `Pillow` (menghindari bug `drawtext` FFmpeg di Windows).
- [ ] **T4.2 — Beat Composer (`scripts/03_compose_beats.py`):**
  - Render tiap beat ke `work/beat_XXX.mp4` (`1920x1080`, `30fps`, `libx264`, `yuv420p`, tanpa audio).
  - **Foto:** Tambahkan latar belakang *blurred* jika bukan 16:9 + animasi gerak **Ken Burns** halus (gunakan `cv2.warpAffine` / upscale 2x agar bebas *jitter*).
  - **Video:** Potong tepat dari *keyframe* terbaik sepanjang durasi beat, samakan ke 30fps dan 16:9.
  - Tempelkan overlay PNG *Archive Badge* dan filter warna/vignette tipis.
  - Dukung *auto-resume* (skip klip yang sudah ada) dan batasi *worker* paralel (2–3 proses).
- [ ] **T4.3 — Final Assembler (`scripts/04_assemble_video.py`):**
  - Gabungkan seluruh `work/beat_*.mp4` via **FFmpeg `concat` demuxer** (`-c copy`) agar hemat RAM.
  - Tambahkan klip *End Credits* di akhir.
  - Gabungkan `vo.wav` + BGM looping (volume `-24 dB` atau `sidechaincompress` + fade-in/out 2 detik).
  - Simpan `final_output.mp4` dan perbarui `vault/usage_history.json`.
- **Kriteria Selesai:** `ep00_smoke_test/final_output.mp4` terputar mulus di 1080p 30fps, audio sinkron, badge terbaca jelas, dan riwayat aset tercatat.

---

### Fase 5: Orkestrasi PowerShell & Uji Skala Penuh (Estimasi: 2 Hari)
**Tujuan:** Menjalankan produksi harian dengan satu perintah PowerShell tanpa membuka Antigravity.

- [ ] **T5.1 — Skrip Orkestrasi (`run_episode.ps1`):**
  - Parameter: `-EpisodeDir`, `-StartFrom` (mis. `02`), `-Force`, dan `-CleanWork`.
  - Aktifkan `.venv`, jalankan `00a` hingga `04` berurutan, hentikan jika `$LASTEXITCODE -ne 0`, dan catat durasi tiap tahap ke `pipeline.log`.
- [ ] **T5.2 — Uji Produksi Penuh (15 Menit):** Jalankan `ep01_produksi_perdana` (15 menit) penuh lewat PowerShell dan catat metrik kinerja (waktu render, puncak RAM, ukuran folder `work/`).
- **Kriteria Selesai:** Satu perintah PowerShell menyelesaikan video 15 menit siap unggah tanpa error.

---

### Fase 6: Enhancement Pasca-MVP (Opsional)
- [ ] **T6.1 — 2.5D Parallax *Hero Shots*:** Integrasikan Depth Anything V2 Small khusus untuk 8–10 beat pembuka/klimaks.
- [ ] **T6.2 — Ekspor Draft CapCut:** Buat `scripts/04b_export_capcut.py` untuk mengonversi `visual_plan.json` ke `draft_content.json` CapCut PC jika ingin sentuhan manual di timeline.

---

## 4. Mitigasi Risiko Teknis

1. **Ken Burns Bergetar (*Jitter*):** Gunakan interpolasi *sub-pixel* (`cv2.warpAffine`) atau upscale 2x sebelum `zoompan`.
2. **RAM Penuh saat Perakitan:** Wajib gunakan FFmpeg `concat` demuxer (`-c copy`) untuk menggabungkan ratusan klip beat yang spesifikasinya sudah diseragamkan.
3. **Rate Limit Downloader:** Wajib pasang `User-Agent` kustom dan jeda `1.0` detik antar-request.
4. **Kualitas Monetisasi YouTube:** Larang bahasa klise AI di prompt narasi, jaga ritme jeda VO, dan selalu tampilkan *archive badge* serta *end credits*.