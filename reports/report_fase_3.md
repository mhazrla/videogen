# Laporan Penyelesaian Fase 3: Semantic Visual Matcher & Pacing Director

- **Status:** SELESAI (Lulus Uji Mandiri)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **T3.1 — Segmentasi Beat:** Mengelompokkan 24 blok `narasi.srt` menjadi **18 beats** berdurasi ~4–8 detik yang kontinyu dari `0.000s` hingga `101.968s` (`Sum dur: 101.968 == 101.968`, `Gaps/overlaps: 0`).
- [x] **T3.2 — Indeksasi OpenCLIP + Cache Lokal:** Menggunakan `open-clip-torch` (`ViT-B-32`, `laion2b_s34b_b79k`), mengekstrak 1 vektor per foto dan hingga 4 keyframe non-gelap (20/40/60/80%) per video ke `vault/clip_cache.npz` (46 vektor dari 28 aset).
- [x] **T3.3 — Matching & Guardrail (`scripts/02_visual_matcher.py`):**
  - Cosine similarity antara teks beat + `era_context` (`brief.json`) dengan kandidat media.
  - Anti-Repeat 5 episode (`vault/usage_history.json`) & Intra-Episode Dedupe (11 foto unik, 0 pengulangan).
  - Aturan ritme visual (1 pengalihan ke video otomatis saat foto berturut-turut >= 3) + penetapan `motion_effect` (`ken_burns_in`, `ken_burns_out`, `pan_left`, `pan_right`, `static_clip`) dan `clip_start_sec` keyframe terbaik untuk video.
- [x] **T3.4 — Output Wajib:** `visual_plan.json` (lolos `VisualPlan`), `work/pacing_report.txt`, dan `work/storyboard_preview.html` (beserta thumbnail di `work/thumbs/`).

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `src/schemas.py` | Menambahkan field `clip_start_sec`, `motion_effect`, dan `source_badge_text` pada `VisualBeat` |
| `scripts/02_visual_matcher.py` | Segmentasi beat, indeksasi OpenCLIP + `clip_cache.npz`, matching + guardrails, serta generator laporan & HTML |
| `episodes/ep00_smoke_test/visual_plan.json` | Rencana visual 18 beat tervalidasi `VisualPlan` |
| `episodes/ep00_smoke_test/work/pacing_report.txt` | Ringkasan statistik pacing, distribusi media, dan cache |
| `episodes/ep00_smoke_test/work/storyboard_preview.html` | Preview storyboard interaktif untuk pengecekan cepat di browser |
| `reports/report_fase_3.md` | Laporan hasil penyelesaian dan pengujian Fase 3 |

---

## 3. Isi `pacing_report.txt`, Contoh `visual_plan.json`, & Bukti Cache

### A. Isi `episodes/ep00_smoke_test/work/pacing_report.txt`
```text
PACING REPORT — ep00_smoke_test
================================================
Total Duration       : 101.968s
Total Beats          : 18
Photo Beats          : 11 (61.1%)
Video Beats          : 7 (38.9%)
Avg Cosine Similarity: 0.2928
Unique Photos Used   : 11 (0 intra-episode repeats)
Anti-Repeat Skips    : 0
Rhythm Video Switches: 1
CLIP Cache Hits      : 28 | Newly Indexed: 0
Execution Time       : 2.12s
```

### B. Contoh Entri `visual_plan.json` (Foto & Video)
```json
{
  "beat_index": 1,
  "start_sec": 0.0,
  "end_sec": 6.88,
  "duration_sec": 6.88,
  "narration_text": "Before the humming mainframes of the Apollo program ever lit up a console, the arithmetic of the cosmos was solved by hand.",
  "chapter_number": 1,
  "chapter_title": "Human Computers of the Space Race",
  "is_chapter_start": true,
  "asset_filename": "wikimedia_50107768.jpg",
  "media_type": "image",
  "similarity_score": 0.3455,
  "clip_start_sec": null,
  "video_start_sec": null,
  "motion_effect": "ken_burns_in",
  "source_badge_text": "Wikimedia Commons · Public domain",
  "archive_label": "Wikimedia Commons · Public domain"
}
```
```json
{
  "beat_index": 3,
  "start_sec": 15.22,
  "end_sec": 19.63,
  "duration_sec": 4.41,
  "narration_text": "mechanical calculators. These human computers were predominantly women,",
  "chapter_number": 1,
  "chapter_title": "Human Computers of the Space Race",
  "is_chapter_start": false,
  "asset_filename": "archive_0649_Television_Commercials_Color_Camera_Only_20_01_02_00.mp4",
  "media_type": "video",
  "similarity_score": 0.3317,
  "clip_start_sec": 20.99,
  "video_start_sec": 20.99,
  "motion_effect": "static_clip",
  "source_badge_text": "Internet Archive (Prelinger) · Public Domain",
  "archive_label": "Internet Archive (Prelinger) · Public Domain"
}
```

### C. Bukti Pengujian Cache & Idempotensi (Exit Code `0`)
- **Run Pertama (unduh model + indeks 28 aset baru):** `92.71s` (`Updated clip_cache.npz (46 vectors)`)
- **Run Kedua (`--force` memakai `clip_cache.npz`):** **`2.12s`** (`28 cache hits, 0 newly indexed`)
- **Run Ketiga (tanpa `--force`, uji idempotensi):**
  `09:46:34 [INFO] Idempotent skip: visual_plan.json, pacing_report.txt, and storyboard_preview.html already exist.`
- **Verifikasi Kontinuitas Beat:**
  `Sum dur: 101.968 == 101.968 | Gaps/overlaps: 0`

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
- Tidak ada bug runtime. Pada eksekusi pertama, bobot model `ViT-B-32` (`laion2b_s34b_b79k`) perlu diunduh sekali ke cache HuggingFace lokal; setelah itu seluruh eksekusi berjalan 100% offline di sandbox dalam ~2 detik.

---

## 5. Panduan Verifikasi Manual di PowerShell
```powershell
.\.venv\Scripts\Activate.ps1

# Uji re-run cepat memakai clip_cache.npz
python scripts/02_visual_matcher.py --episode episodes/ep00_smoke_test --force

# Buka storyboard preview di browser default Windows
Start-Process episodes/ep00_smoke_test/work/storyboard_preview.html
```
