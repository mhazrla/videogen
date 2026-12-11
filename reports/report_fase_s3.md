# Laporan Penyelesaian Fase S3: Brief & Prompt Studio + Skema Multi-Kanvas

- **Status:** SELESAI (Lulus Uji Mandiri)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **S3.1 — Perluasan Skema Backward-Compatible (`src/schemas.py`, `00a`, `01a`):**
  - Menambahkan field opsional pada `BriefConfig` (`canvas_format`, `upload_target`, `style_preset_id`, `custom_system_prompt`, `hook_angle`, `forbidden_cliches`, `bgm_track`, `font_preset`, `sources_enabled`, `burn_subtitles`, `include_end_credits`).
  - `ep00_smoke_test/brief.json` dan `ep01_e2e_test/brief.json` tetap 100% valid dengan default `landscape` & `youtube_main`.
  - `00a_generate_script.py` mendukung mode `youtube_shorts` (1 bab padat ~110–145 kata, hook tajam di kalimat pertama, `custom_system_prompt`, `forbidden_cliches`).
  - `01a_fetch_assets.py` menghormati `sources_enabled`.
- [x] **S3.2 — Backend Brief & Prompt Studio (`studio/briefs.py`):**
  - 4 preset gaya bawaan (`nostalgia_1960s_us`, `space_archive_doc`, `mystery_folklore_id`, `shorts_micro_history`) + CRUD custom template (`data/brief_presets.json`).
  - *Reference Transcript Style Analyzer* via Gemini, *Smart Canvas/Target Resolver* (dengan override manual), Generator `brief.json` tunggal/batch, *Voice Preview* `edge-tts` (`data/voice_previews/`), dan *Thumbnail / Cover Prompt Generator* (`.txt` & Google Flow AI `.json`).
- [x] **S3.3 — REST API, Unified CLI, & SPA Tab (`server.py`, `cli.py`, `web/modules/brief_studio.js`):**
  - Endpoint `/api/briefs/presets`, `/api/briefs/analyze-style`, `/api/briefs/generate`, `/api/briefs/thumbnails`, `/api/briefs/voice-preview`, `/api/briefs/episodes`, `/api/briefs/voices`.
  - Subcommand `cli.py brief` dan tab **Brief Studio** di SPA yang menangkap *handoff* `localStorage` dari tab Trend Research.

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `src/schemas.py` | Perluasan `BriefConfig` dengan field multi-kanvas & upload target (backward-compatible) |
| `scripts/00a_generate_script.py` | Dukungan `youtube_shorts` (1 bab padat), `hook_angle`, `custom_system_prompt`, `forbidden_cliches` |
| `scripts/01a_fetch_assets.py` | Filter sumber pengunduhan berdasarkan `sources_enabled` |
| `studio/briefs.py` | Preset CRUD, Style Analyzer, Brief Generator, Voice Preview, & Thumbnail Prompt Generator |
| `server.py` | Endpoint `/api/briefs/*` terhubung ke `JobManager` |
| `cli.py` | Subcommand `cli.py brief` (`--topic`, `--target`, `--canvas`, `--preset`, `--create-episode`, `--thumbnails-out`) |
| `web/modules/brief_studio.js` | UI tab Brief & Prompt Studio + handoff Trend Research |
| `web/app.js` | Integrasi modul `brief_studio.js` |
| `tests/test_fase_s3.py` | Unit & integration tests untuk Fase S3 |
| `episodes/ep02_shorts_test/brief.json`, `outline.json`, `narasi.txt`, `thumbnail_prompts.txt` | Artefak uji live episode Portrait Shorts |
| `reports/report_fase_s3.md` | Laporan hasil penyelesaian dan pengujian Fase S3 |

---

## 3. Bukti Pengujian

### A. Unit & Integration Tests S1 + S2 + S3 (`python -m unittest discover -s tests -v`)
```text
Ran 16 tests in 0.328s

OK
```
Seluruh 16 test (Fase S1, S2, dan S3) lulus (`exit code 0`).

### B. Isi `episodes/ep02_shorts_test/brief.json` (Hasil `cli.py brief`)
```json
{
  "episode_id": "ep02_shorts_test",
  "title": "The 1202 Alarm That Saved Apollo 11",
  "topic": "The 1202 computer alarm that almost aborted Apollo 11 seconds before lunar touchdown",
  "target_duration_minutes": 0.85,
  "language": "en",
  "voice": "en-US-AndrewNeural",
  "canvas_format": "portrait",
  "upload_target": "youtube_shorts",
  "style_preset_id": "shorts_micro_history",
  "burn_subtitles": true,
  "include_end_credits": false
}
```

### C. Cuplikan `episodes/ep02_shorts_test/narasi.txt` (1 Bab, 123 Kata)
> Seconds before humanity's first lunar landing, a terrifying computer error flashed on the dashboard, threatening to abort history in the making. Three minutes from the surface of the moon, the Apollo 11 guidance computer choked on a flood of radar data. The yellow warning light demanded attention. Neil Armstrong and Buzz Aldrin looked down at code 1202. The mission was seconds from a catastrophic termination.

### D. Contoh Output Thumbnail Prompt (`episodes/ep02_shorts_test/thumbnail_prompts.txt`)
```text
[1] Over-the-shoulder dashboard panic (9:16)
An extreme close-up, over-the-shoulder archival shot inside the Apollo 11 Lunar Module cockpit. The central dashboard instrument panel glows with an amber 1202 warning light cutting through deep shadows... aspect ratio 9:16
```

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
- Tidak ada kendala runtime. Seluruh perluasan skema tetap 100% kompatibel dengan `ep00_smoke_test` dan `ep01_e2e_test`, sementara `ep02_shorts_test` menghasilkan naskah 1 bab padat (123 kata) dalam 12 detik.

---

## 5. Panduan Verifikasi Manual di PowerShell / Browser
```powershell
# 1. Jalankan seluruh unit test (S1 + S2 + S3)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 2. Uji buat brief & thumbnail via CLI
.\.venv\Scripts\python.exe cli.py brief --topic "Apollo 11 1202 alarm" --target youtube_shorts --canvas portrait --preset shorts_micro_history

# 3. Buka Studio Web UI (port 8766) -> tab Brief Studio
.\run.bat
```
