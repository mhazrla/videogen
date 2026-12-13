# Laporan Penyelesaian FASE S9 — Autonomous Editorial Engine

**Status:** Selesai & Lulus Pengujian Penuh  
**Tanggal Penyelesaian:** 2026-12-13  

---

## 1. Checklist Tugas
- **T.S9.1 — Perluasan Skema Backward-Compatible (`src/schemas.py`)**: Selesai. Menambahkan `enable_fact_grounding`, `enable_vision_qc`, `vision_qc_max_retries` pada `BriefConfig` (default aman `False`) serta `vision_qc_status`, `vision_qc_note`, dan `candidate_backups` pada `VisualBeat`.
- **T.S9.2 — Wikipedia Fact-Grounding (`src/fact_grounder.py` & `00a_generate_script.py`)**: Selesai. Mengambil fakta terverifikasi dari Wikipedia API publik (`User-Agent` sopan, tanpa API key), menyimpannya ke `facts.json`, menyisipkan blok `VERIFIED FACT SHEET (DO NOT HALLUCINATE NUMBERS/DATES)` ke prompt `00a`, dan menyediakan fallback aman saat offline.
- **T.S9.3 — Sumber Video Public Domain Engineering (`src/pd_fetchers.py`, `01a`, `02`)**: Selesai. Menambahkan fetcher `nasa` (`images-api.nasa.gov`), `wikimedia_video` (`filetype:video` + konversi otomatis `.webm`/`.ogv` ke `.mp4` `yuv420p` via FFmpeg, batas `<= 45 MB`), serta `dvids` opsional via `DVIDS_API_KEY` (skip bersih bila kosong). `02_visual_matcher.py` mengenali prefix `nasa_`, `wikivid_`, dan `dvids_` pada filter `sources_enabled`.
- **T.S9.4 — Vision LLM Auto-QC & Auto-Swap (`src/vision_qc.py`, `studio/gemini_pool.py`, `02`)**: Selesai. Menggabungkan 12 thumbnail per batch menjadi contact sheet `4x3` (`1280x540`) berlabel `#01`–`#12`, diaudit via Gemini Vision (`generate_vision`), menukar beat `fail` ke kandidat di `candidate_backups` dengan cooldown anti-repeat 12 beat, verifikasi ulang 1 batch mini (`vision_qc_max_retries`), menyimpan `work/vision_qc_report.json`, dan mencatat metrik di `work/pacing_report.txt`.
- **T.S9.5 — Integrasi Studio Workbench, Preset, CLI, & Frontend**: Selesai. Preset `halal_mega_engineering` & `halal_islamic_science` diperbarui (`nasa`, `wikimedia_video`, `enable_fact_grounding=True`, `enable_vision_qc=True`); Storyboard UI menampilkan badge `QC: PASS` / `QC: AUTO-SWAPPED` / `QC: FLAGGED`; Packaging checklist menampilkan status Fact Grounding & Vision QC; `cli.py brief` mendukung `--fact-grounding` dan `--vision-qc`.
- **T.S9.6 — Uji Mandiri & Deliverable**: Selesai (`41/41` unittest Fase S1–S9 lulus 100%).

---

## 2. Arsitektur Batch Vision QC & Estimasi Konsumsi Request (72 Beat)
- **Ukuran Grid:** `4 x 3` (`320 x 180` per sel → total `1280 x 540` JPEG per batch, `BATCH_SIZE = 12`).
- **Estimasi Request untuk Episode 72 Beat:**
  - **Pass Awal:** `72 / 12 = 6` request Gemini Vision (menggantikan 72 request individual → hemat ~91% API call).
  - **Retry Verification (`vision_qc_max_retries = 1`):** `1` batch mini tambahan apabila ada beat yang di-`auto_swapped` (mis. 1–12 beat tertukar).
  - **Total Estimasi:** `6–7` request Gemini Vision per episode 8–10 menit, dengan safe fallback otomatis mempertahankan rencana awal bila quota habis.

---

## 3. Daftar File yang Dibuat / Dimodifikasi
- `src/schemas.py` — Perluasan `BriefConfig` & `VisualBeat` (backward-compatible).
- `src/fact_grounder.py` *(baru)* — Ekstraktor Wikipedia API (`facts.json`) & formatter prompt.
- `src/pd_fetchers.py` *(baru)* — Fetcher `nasa`, `wikimedia_video` (FFmpeg H.264), & `dvids`.
- `src/vision_qc.py` *(baru)* — Generator contact sheet `4x3`, auditor Gemini Vision, & logika Auto-Swap.
- `studio/gemini_pool.py` — Menambahkan `generate_vision()` dengan rotasi key & model fallback.
- `scripts/00a_generate_script.py` — Integrasi `enable_fact_grounding` ke outline & narasi.
- `scripts/01a_fetch_assets.py` — Integrasi `nasa`, `wikimedia_video`, & `dvids` dengan kuota dinamis.
- `scripts/02_visual_matcher.py` — Pengenalan prefix baru, penyimpanan `candidate_backups`, pemanggilan `run_vision_qc_and_autoswap()`, dan metrik Vision QC di `pacing_report.txt`.
- `studio/briefs.py`, `studio/storyboard.py`, `studio/packaging.py`, `server.py`, `cli.py` — Integrasi preset, API, checklist, & flag CLI.
- `web/modules/brief_studio.js`, `web/modules/storyboard.js` — Kontrol UI Fact-Grounding, Vision QC, sumber PD baru, serta badge QC di Storyboard.
- `tests/test_fase_s9.py` *(baru)* — Suite unit & integration test Fase S9.

---

## 4. Bukti Pengujian (`python -m unittest discover -s tests -v`)
```text
test_fact_grounder_wikipedia_and_offline_fallback ... ok
test_pd_fetchers_and_matcher_source_prefixes ... ok
test_presets_packaging_flask_and_backward_compat ... ok
test_vision_qc_contact_sheet_autoswap_and_fallback ... ok
...
Ran 41 tests in 17.023s

OK
```
Seluruh **41/41** test Fase S1–S9 lulus (`exit code 0`).

---

## 5. Panduan Aktivasi Fact-Grounding & Vision Auto-Swap
1. **Episode Baru via CLI:**
   ```powershell
   .\.venv\Scripts\python.exe cli.py brief --topic "Hoover Dam Concrete Engineering" --preset halal_mega_engineering --fact-grounding --vision-qc --create-episode
   ```
   *(Atau via Web UI tab **Brief & Prompt Studio** dengan mencentang **Wikipedia Fact-Grounding** dan **Vision LLM Auto-QC & Auto-Swap**).*
2. **Episode Lama (`brief.json` yang sudah ada):**
   Tambahkan `"enable_fact_grounding": true` dan `"enable_vision_qc": true` di `episodes/<ep>/brief.json`, lalu jalankan ulang tahap terkait:
   ```powershell
   .\.venv\Scripts\python.exe scripts/00a_generate_script.py --episode episodes/<ep> --force
   .\.venv\Scripts\python.exe scripts/02_visual_matcher.py --episode episodes/<ep> --force
   ```
