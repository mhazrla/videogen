# Implementation Plan: Videogen Documentary Studio Workbench (Fase S1 – S5)

Dokumen ini merupakan panduan arsitektur dan rincian tugas untuk membangun **lapisan Studio Workbench** (Web UI lokal + Unified CLI + Multi-Gemini Key Pool + Riset Niche + Brief Studio + Storyboard Workbench + YouTube Packaging) di atas *engine* utama `videogen` (Fase 0–5) dengan mengadopsi pola arsitektur `adobe-stock-studio`.

* **Prinsip Kompatibilitas:** Seluruh skrip *engine* lama (`scripts/00a`–`04` dan `run_episode.ps1`) tetap dipertahankan agar produksi *headless* via PowerShell tetap berjalan mulus dan *backward-compatible* dengan `ep00_smoke_test` & `ep01_e2e_test`.
* **Dukungan Multi-Format:** Mendukung pilihan ukuran kanvas (**Landscape 16:9** `1920x1080` & **Portrait 9:16** `1080x1920`) serta target upload (**YouTube Main Video** & **YouTube Shorts**).

---

## 1. Kebutuhan Tambahan (*Prerequisites*)

* **Environment Eksisting:** `.venv` Python 3.12, FFmpeg/FFprobe, dan seluruh paket Fase 0–5 sudah terpasang.
* **Paket Python Tambahan (`requirements.txt`):**
  * `flask` — Backend REST API & penyaji SPA lokal.
  * `waitress` — Production WSGI server ringan untuk Windows agar *background jobs* stabil.
* **API Key:** Satu atau lebih Gemini API Key gratis dari Google AI Studio (disimpan lokal di `data/gemini_keys.json` melalui tab Settings, tidak pernah di-commit ke Git).

---

## 2. Matriks Konfigurasi Kanvas & Target Upload

Studio dan *engine* akan menyesuaikan perilaku produksi secara otomatis berdasarkan `upload_target` dan `canvas_orientation` di `brief.json`:

| Parameter | `youtube_main` (Video Utama) | `youtube_shorts` (YouTube Shorts) |
| :--- | :--- | :--- |
| **Default Kanvas** | `landscape` (`1920x1080`, 16:9, 30fps) | `portrait` (`1080x1920`, 9:16, 30fps) |
| **Target Durasi** | Bebas (mis. 5 – 60 menit) | Maksimal **58 detik** (~115–135 kata) |
| **Struktur Naskah (`00a`)** | Multi-bab kronologis (`outline.json`) | 1 segmen padat, *hook* tajam di 3 detik pertama |
| **Ritme Beat (`02`)** | 4.0 – 8.0 detik per beat | 2.0 – 4.0 detik per beat (*fast pacing*) |
| **Overlay & Safe Zone (`03`)** | Badge pojok kanan atas, Lower Third kiri bawah, End Credits 7 detik | Badge di *top safe-zone* (hindari tombol kanan & UI bawah Shorts), tanpa Lower Third bab, opsi *burn-in subtitle* aktif, End Credits dilewati/opsional 2 detik |
| **Packaging SEO (`packaging.py`)** | 5 Judul CTR, Deskripsi panjang + **Auto-Chapter Timestamps** + Atribusi penuh, Tags, Prompt Thumbnail 16:9 | Judul singkat (< 80 karakter), `#Shorts` + 3–5 hashtag, Deskripsi ringkas + Atribusi untuk *Pinned Comment*, Prompt Cover 9:16 |

*(Pengguna tetap dapat mengubah `canvas_orientation` atau `burn_subtitles` secara manual di Brief Studio jika ingin variasi khusus).*

---

## 3. Arsitektur Folder Integrasi

```text
videogen/
├── server.py                      # Flask + Waitress HTTP server & REST API (127.0.0.1:8765)
├── cli.py                         # Unified CLI (serve, trend, brief, run, package)
├── run.bat                        # Launcher Windows -> buka http://127.0.0.1:8765/
├── run_episode.ps1                # Tetap dipertahankan (produksi headless PowerShell)
├── DESIGN.md                      # Spesifikasi desain WCAG AA (Dark & Light theme)
├── studio/                        # Package backend Studio Workbench
│   ├── __init__.py
│   ├── config.py                  # Settings & CRUD multi-key (data/gemini_keys.json)
│   ├── gemini_pool.py             # Priority failover, round-robin, cooldown 60s, model fallback
│   ├── jobs.py                    # Persistent JobManager (background worker + live log)
│   ├── trends.py                  # Hybrid niche research, seasonal calendar, Niche Checker
│   ├── briefs.py                  # Style presets, Style Analyzer, generator brief.json & thumbnail prompt
│   ├── pipeline_bridge.py         # Jembatan ke scripts/00a..04 + checkpoint & live log
│   ├── storyboard.py              # API review/swap aset visual_plan.json & manajemen vault/assets
│   ├── packaging.py               # Generator YouTube Main & Shorts SEO, timestamps, compliance
│   └── workflows.py               # Orkestrator 6-stage start-anywhere di Web UI
├── web/                           # Vanilla JS / CSS / HTML SPA (Dark & Light mode)
│   ├── index.html
│   ├── tokens.css
│   ├── styles.css
│   ├── app.js
│   └── modules/
│       ├── workflow.js
│       ├── trends.js
│       ├── brief_studio.js
│       ├── storyboard.js
│       ├── packaging.js
│       └── settings.js
├── data/                          # Runtime state lokal (gitignored: gemini_keys.json, history)
├── src/                           # Engine inti Fase 0–5 (diperluas backward-compatible)
├── scripts/                       # Engine inti Fase 1–4 (00a .. 04)
├── tests/                         # Unit & integration test suite (unittest)
└── reports/                       # Laporan wajib tiap fase (report_fase_sX.md & .zip)
```

---

## 4. Breakdown Tugas Detail per Fase (Fase S1 – S5)

### Fase S1: Pondasi Studio, Multi-Gemini Key Pool, & Persistent JobManager
- [ ] **S1.1 — Dependensi & Keamanan:** Tambahkan `flask` dan `waitress` ke `requirements.txt`, pasang di `.venv`, dan tambahkan `data/` serta `gemini_keys.json` ke `.gitignore`.
- [ ] **S1.2 — Config & Multi-Key Pool (`studio/config.py`, `studio/gemini_pool.py`):**
  - CRUD banyak Gemini API Key bernama di `data/gemini_keys.json` (selalu *masked* pada response API).
  - Mode routing *Priority Failover* dan *Round-Robin*, cooldown otomatis 60 detik pada `429/5xx/timeout`, skip key tidak valid pada `401/403`, opsi *Model Fallback*, dan endpoint *Live Key Health Test*.
  - Hubungkan `src/llm_client.py` agar otomatis memakai `gemini_pool.py` jika ada key di `data/gemini_keys.json`, dengan fallback ke `.env` atau Ollama.
- [ ] **S1.3 — Background JobManager (`studio/jobs.py`):** Menjalankan proses panjang di *background* dengan status (`queued`, `running`, `completed`, `failed`), *live log streaming/polling*, dan persistensi riwayat job di `data/jobs.json`.
- [ ] **S1.4 — Server, CLI, & SPA Shell (`server.py`, `cli.py`, `run.bat`, `DESIGN.md`, `web/`):**
  - Web UI Vanilla JS dengan toggle Dark/Light mode, navigasi tab, Persistent Background Job Drawer di bagian bawah layar, dan tab **Settings & API Keys** yang berfungsi penuh.
  - CLI `python cli.py serve --port 8765 --open`.
- **Kriteria Selesai:** Server menyala via Waitress, `unittest` untuk `gemini_pool` & `jobs` lolos, dan `src/llm_client.py` tetap kompatibel dengan `ep00_smoke_test`.

---

### Fase S2: Hybrid Niche & Topic Research (`studio/trends.py` & `web/modules/trends.js`)
- [ ] **S2.1 — Hybrid Signal Collector:** Menggabungkan sinyal autocomplete publik YouTube/Google (ringan via HTTP), kalender sejarah/musiman 1–3 bulan ke depan, dan input paste opsional dari YouTube Studio/kompetitor.
- [ ] **S2.2 — Opportunity & Archive Scoring:** Menggunakan `gemini_pool` untuk menilai ide topik berdasarkan: potensi CTR, **ketersediaan arsip publik domain** (Wikimedia/Prelinger), risiko klaim hak cipta, dan rekomendasi format (`youtube_main` vs `youtube_shorts`).
- [ ] **S2.3 — Niche Checker & Riwayat:** Cek kelayakan niche spesifik, simpan riwayat riset ke `data/trends_history.json`, sediakan CLI `cli.py trend`, dan tombol **1-click Send to Brief Studio**.
- **Kriteria Selesai:** API `/api/trends/*`, CLI `cli.py trend`, dan UI tab Trend Research berjalan lancar dan lolos `unittest`.

---

### Fase S3: Brief & Prompt Studio + Upgrade Multi-Canvas Engine
- [ ] **S3.1 — Perluasan Skema & Engine Multi-Canvas (Backward-Compatible):**
  - Perluas `BriefConfig` di `src/schemas.py` dengan field opsional ber-default aman: `upload_target` (`"youtube_main"` | `"youtube_shorts"`), `canvas_orientation` (`"landscape"` | `"portrait"`), `burn_subtitles` (`bool`), `style_preset_id`, `custom_system_prompt`, `hook_angle`, `forbidden_cliches`, `bgm_track`, `font_preset`, `sources_enabled`.
  - Perbarui `00a_generate_script.py` (mode Shorts <= 58 detik + *custom_system_prompt*), `02_visual_matcher.py` (pacing 2–4s untuk Shorts, 4–8s untuk Main), `src/overlay_builder.py` (dimensi dinamis `1920x1080` & `1080x1920` + *safe zone* Shorts), `03_compose_beats.py` (render sesuai kanvas + opsi *burn-in subtitle* via Pillow/FFmpeg), dan `04_assemble_video.py` (End Credits dinamis / skip untuk Shorts).
- [ ] **S3.2 — Brief & Prompt Studio (`studio/briefs.py` & `web/modules/brief_studio.js`):**
  - Preset gaya dokumenter bawaan + CRUD custom template.
  - *Reference Style Analyzer* via Gemini (ekstrak gaya bahasa & struktur dari contoh transkrip/naskah).
  - Pemilih `upload_target` (YouTube Main / Shorts) dan `canvas_orientation` (Landscape 16:9 / Portrait 9:16) yang otomatis menyesuaikan durasi, pacing, dan opsi *burn-in subtitle*.
  - Pemilih suara `edge-tts` + tombol **Preview Suara** (render sampel 3 detik).
  - Generator `brief.json` tunggal maupun *batch* (langsung membuat folder `episodes/<id>/brief.json`) serta generator **Prompt Thumbnail / Cover** (ekspor `.txt` dan JSON kompatibel Google Flow AI).
  - CLI `cli.py brief`.
- **Kriteria Selesai:** Uji render *smoke test* baru berformat **Portrait 9:16 / YouTube Shorts** (`ep02_shorts_test`, ~30–45 detik) menghasilkan `final_output.mp4` beresolusi `1080x1920` valid via `ffprobe`, sementara `ep00_smoke_test` (Landscape) tetap lolos tanpa error.

---

### Fase S4: Pipeline Bridge, Storyboard Workbench, & Asset Manager
- [ ] **S4.1 — Pipeline Bridge & 6-Stage Workflow (`studio/pipeline_bridge.py`, `studio/workflows.py`, `web/modules/workflow.js`):**
  - Jalankan tahapan `00a` sampai `04` lewat `JobManager` dengan dukungan *Start From* tahap mana pun, `-Force`, dan jeda **Checkpoint** setelah `00a` (edit `narasi.txt` langsung di browser) serta setelah `02` (review visual sebelum render).
- [ ] **S4.2 — Storyboard & Vault Workbench (`studio/storyboard.py`, `web/modules/storyboard.js`):**
  - Tampilkan seluruh beat dari `visual_plan.json` secara interaktif (thumbnail, teks narasi, skor OpenCLIP, status Anti-Repeat).
  - Fitur **Swap Asset per Beat** (pilih pengganti dari `vault/media/`), ubah `motion_effect`, dan simpan kembali ke `visual_plan.json` sebelum lanjut ke tahap `03`.
  - Pemutar preview inline untuk `vo.wav` dan `final_output.mp4`, serta manajemen upload file ke `assets/fonts/` dan `assets/bgm/`.
- **Kriteria Selesai:** Dapat mengedit narasi, menukar 1 aset beat lewat API/UI, dan menjalankan render ulang tahap `03`–`04` lewat `JobManager` hingga sukses.

---

### Fase S5: YouTube Packaging, Compliance, & Uji End-to-End
- [ ] **S5.1 — YouTube Packaging & Compliance (`studio/packaging.py`, `web/modules/packaging.js`):**
  - Membaca `brief.json`, `outline.json`, `visual_plan.json`, dan `.meta.json` untuk menghasilkan paket upload sesuai `upload_target`:
    * **YouTube Main:** 5 variasi Judul CTR, Deskripsi SEO + **Auto-Chapter Timestamps** akurat dari `visual_plan.json` + Daftar Atribusi Publik Domain, Tags, dan *Monetization Compliance Checklist*.
    * **YouTube Shorts:** Judul singkat + `#Shorts`, Deskripsi ringkas, teks Atribusi siap tempel untuk *Pinned Comment*, dan *Checklist* durasi/safe-zone.
  - Ekspor ke `episodes/<ep>/youtube_package.md` dan `youtube_package.json`.
  - CLI `cli.py package`.
- [ ] **S5.2 — Dokumentasi & Uji End-to-End Penuh:**
  - Perbarui `README.md` (panduan Web UI via `run.bat`, `cli.py`, dan `run_episode.ps1`).
  - Jalankan seluruh `unittest` di `tests/` dan uji *end-to-end* untuk kedua format (Landscape Main & Portrait Shorts).
- **Kriteria Selesai:** Seluruh test suite lulus (`exit code 0`), server Waitress bersih tanpa error, dan paket upload YouTube terverifikasi.