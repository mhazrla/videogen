# Laporan Penyelesaian Fase S7: Halal & Modest Visual/Audio Guardrail + Non-Music Mode

- **Status:** SELESAI (Lulus Uji Mandiri & Live OpenCLIP Guardrail)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **S7.1 — Perluasan Skema Backward-Compatible (`src/schemas.py` & `assets/ambient/`):**
  - Menambahkan `visual_guardrail_mode`, `negative_visual_prompts`, `guardrail_sensitivity`, `audio_mode`, dan `ambient_track` pada `BriefConfig` dengan default aman (`off` & `bgm`).
  - Membuat folder `assets/ambient/.gitkeep` untuk suara alam/foley non-musik.
- [x] **S7.2 — Modul Guardrail Visual & Metadata (`src/visual_guardrail.py`):**
  - Profil `halal_modest`, `objects_only`, dan `custom`.
  - Filter metadata *word-boundary* (kata aman seperti `manuscript` & `harbor` tidak salah diblokir oleh `bar`).
  - Scoring OpenCLIP *Zero-Shot Contrastive Probability* (negative prompts vs safe anchors) + *cosine similarity threshold* (`standard` vs `strict`), termasuk evaluasi per keyframe video.
- [x] **S7.3 — Integrasi Engine (`00a`, `02`, `04`):**
  - `00a_generate_script.py`: mengarahkan `visual_keywords` fokus ke objek/mesin/arsitektur/peta saat guardrail aktif.
  - `02_visual_matcher.py`: menyaring kandidat dari `clip_cache.npz`, menulis `work/guardrail_report.json`, menambah baris guardrail di `work/pacing_report.txt` & `storyboard_preview.html`.
  - `04_assemble_video.py`: menghormati `audio_mode` (`voice_only`, `ambient_sfx` dari `assets/ambient/`, atau `bgm`).
- [x] **S7.4 — Integrasi Studio Workbench (`briefs.py`, `storyboard.py`, `packaging.py`, `server.py`, `cli.py`, `web/`):**
  - 2 preset baru: `halal_mega_engineering` & `halal_islamic_science`.
  - Manajemen upload/list `assets/ambient/`, status `guardrail_blocked` di `/api/storyboard/<ep>`, item compliance guardrail di `packaging.py`, opsi CLI (`--guardrail`, `--guardrail-strict`, `--audio-mode`), serta kontrol UI di `brief_studio.js` & `storyboard.js` (termasuk toggle *"Sembunyikan Aset Terblokir Guardrail"*).

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `assets/ambient/.gitkeep` | Folder khusus audio ambient/foley non-musik |
| `src/schemas.py` | Penambahan 5 field opsional guardrail visual & audio mode pada `BriefConfig` |
| `src/visual_guardrail.py` | Metadata word-boundary filter & OpenCLIP contrastive scoring |
| `scripts/00a_generate_script.py` | Arahan `visual_keywords` bebas konten terblokir saat guardrail aktif |
| `scripts/02_visual_matcher.py` | Penyaringan kandidat via `clip_cache.npz` + generator `work/guardrail_report.json` |
| `scripts/04_assemble_video.py` | Dukungan `audio_mode` (`voice_only`, `ambient_sfx`, `bgm`) |
| `studio/gemini_pool.py` | Fallback otomatis ke `fallback_models` saat model mengalami `503 UNAVAILABLE` |
| `studio/briefs.py`, `storyboard.py`, `packaging.py` | 2 preset Halal, manajemen `assets/ambient/`, status blokir storyboard, & compliance check |
| `server.py`, `cli.py` | Dukungan `ambient` upload, field guardrail di `/api/briefs/generate`, & CLI flags |
| `web/modules/brief_studio.js`, `storyboard.js` | Kontrol UI Guardrail, Audio Mode, toggle sembunyikan aset terblokir, & upload Ambient SFX |
| `tests/test_fase_s7.py` | Unit & integration tests Fase S7 |
| `episodes/ep04_halal_guardrail_test/brief.json`, `work/pacing_report.txt`, `work/guardrail_report.json` | Artefak uji live OpenCLIP Guardrail |
| `reports/report_fase_s7.md` | Laporan hasil penyelesaian dan pengujian Fase S7 |

---

## 3. Bukti Pengujian

### A. Suite Test Penuh S1–S7 (`python -m unittest discover -s tests -v`)
```text
Ran 30 tests in 6.584s

OK
```
Seluruh 30 test (Fase S1 sampai S7) lulus (`exit code 0`).

### B. Isi `episodes/ep04_halal_guardrail_test/work/pacing_report.txt`
```text
PACING REPORT — ep04_halal_guardrail_test
================================================
Total Duration       : 54.428s
Total Beats          : 7
Photo Beats          : 5 (71.4%)
Video Beats          : 2 (28.6%)
Avg Cosine Similarity: 0.2425
Unique Photos Used   : 5 (0 intra-episode repeats)
Anti-Repeat Skips    : 53
Rhythm Video Switches: 1
Guardrail Mode       : halal_modest (strict)
Guardrail Skips      : 3
CLIP Cache Hits      : 75 | Newly Indexed: 0
Execution Time       : 2.93s
```

### C. Ringkasan `episodes/ep04_halal_guardrail_test/work/guardrail_report.json`
- **Total Aset Dievaluasi:** `75` (`72` lolos, **`3` diblokir** oleh OpenCLIP dalam 2.93s):
  1. `pixabay_433589.jpg` — `OpenCLIP matched 'a photo of a woman' (sim=0.209)`
  2. `wikimedia_47387467.jpg` — `OpenCLIP matched 'a photo of a woman' (sim=0.208)`
  3. `wikimedia_77649743.jpg` — `OpenCLIP matched 'a photo of a woman' (sim=0.213)`

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
1. **Validasi Pydantic saat preset lama tidak memiliki field S7:** `preset.get("visual_guardrail_mode")` mengembalikan `None` saat memakai preset lama (`shorts_micro_history`).
   - **Solusi:** Menambahkan fallback `or "off"` / `or "standard"` / `or "bgm"` di `studio/briefs.py`.
2. **Model `gemini-3.8-flash` sempat `503 UNAVAILABLE`:** Key pool langsung melakukan cooldown sebelum mencoba `fallback_models`.
   - **Solusi:** Menambahkan logika di `studio/gemini_pool.py` agar `503` mencoba model cadangan terlebih dahulu sebelum mengistirahatkan key.

---

## 5. Panduan Pemakaian Guardrail di Web UI & CLI
```powershell
# 1. Jalankan seluruh suite test (S1–S7)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 2. Buat episode baru mode Halal & Non-Musik via CLI
.\.venv\Scripts\python.exe cli.py brief --topic "History of Astrolabe Engineering" --preset halal_islamic_science --guardrail objects_only --guardrail-strict --audio-mode ambient_sfx --create-episode

# 3. Atau via Web UI (http://127.0.0.1:8766/) -> Brief Studio & Storyboard
.\run.bat
```
