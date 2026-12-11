# Laporan Penyelesaian Fase S2: Hybrid Niche & Topic Research

- **Status:** SELESAI (Lulus Uji Mandiri)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **S2.1 — Perbaikan Port Default:** Port default di `server.py`, `cli.py`, dan `run.bat` diubah dari `8765` menjadi `8766`.
- [x] **S2.2 — Hybrid Signal Collector (`studio/trends.py`):**
  - Penarik sinyal autocomplete publik YouTube (`suggestqueries.google.com`) dengan timeout aman & fallback offline.
  - Kalender momentum sejarah/musiman 1–3 bulan ke depan (`get_upcoming_seasonal_hooks`).
  - Input opsional catatan kompetitor / YouTube Studio.
- [x] **S2.3 — Opportunity & Archive Scoring + Niche Checker:**
  - Scoring potensi CTR, ketersediaan arsip publik domain (Wikimedia/Prelinger), risiko hak cipta, rekomendasi format (`youtube_main` vs `youtube_shorts`), `hook_angle`, dan `search_era_keywords` via `LLMClient` (prioritas `gemini_pool`).
  - Fitur **Niche Checker** (`run_niche_check`) dan riwayat persisten di `data/trends_history.json`.
- [x] **S2.4 — REST API, CLI, & SPA Tab (`server.py`, `cli.py`, `web/modules/trends.js`):**
  - Endpoint `/api/trends/research`, `/api/trends/check`, `/api/trends/history` (via `JobManager`).
  - Subcommand `cli.py trend --seed ...` dan `cli.py trend --check ...`.
  - Tab **Trend Research** dengan tombol **1-Click Send to Brief Studio** (`localStorage` handoff).

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `server.py` | Port default `8766` + endpoint `/api/trends/research`, `/api/trends/check`, `/api/trends/history` |
| `cli.py` | Port default `8766` + subcommand `cli.py trend` (`--seed`, `--check`, `--lang`, `--target`) |
| `run.bat` | Diperbarui ke port `8766` |
| `studio/trends.py` | Modul riset hybrid (autocomplete, kalender sejarah, scoring Gemini, Niche Checker, `trends_history.json`) |
| `web/modules/trends.js` | UI tab Trend Research + Niche Checker + riwayat + 1-Click Send to Brief Studio |
| `web/app.js` | Integrasi modul `trends.js` ke router SPA |
| `tests/test_fase_s2.py` | Unit & integration tests untuk Fase S2 |
| `reports/report_fase_s2.md` | Laporan hasil penyelesaian dan pengujian Fase S2 |

---

## 3. Bukti Pengujian

### A. Unit & Integration Tests S1 + S2 (`python -m unittest discover -s tests -v`)
```text
Ran 11 tests in 0.325s

OK
```
Seluruh 6 test Fase S1 dan 5 test Fase S2 lulus (`exit code 0`).

### B. Uji Live CLI (`python cli.py trend --seed "Apollo 11" --lang en --target both`)
```text
=== TREND RESEARCH: Apollo 11 (en, both) ===
Autocomplete Signals (18): apollo 11, apollo 11 launch, apollo 11 moon landing, apollo 11 sfs, apollo 11 jamie, apollo 11 landing
  1. [youtube_main] The 7-Minute Warning That Almost Aborted Apollo 11 (CTR=94, Archive=98, Risk=low)
  2. [youtube_shorts] What Neil Armstrong Actually Saw Out His Window (CTR=92, Archive=95, Risk=low)
  3. [youtube_main] Before Apollo 11: The Forgotten Tragedy of Apollo 1 (CTR=91, Archive=90, Risk=low)
  4. [youtube_shorts] The Secret Soundtrack That Played Inside Apollo 11 (CTR=87, Archive=85, Risk=low)
  5. [youtube_main] The Real Reason We Stopped Going Back to the Moon (CTR=89, Archive=92, Risk=low)
```

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
- Tidak ada kendala runtime. Pencarian autocomplete publik dan scoring Gemini berjalan lancar pada uji live, serta di-mock bersih pada `tests/test_fase_s2.py` agar `unittest` tetap berjalan offline di sandbox.

---

## 5. Panduan Verifikasi Manual di PowerShell / Browser
```powershell
# 1. Jalankan seluruh unit test (S1 + S2)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 2. Uji riset topik & Niche Checker via CLI
.\.venv\Scripts\python.exe cli.py trend --seed "Cold War submarines" --lang en --target youtube_main
.\.venv\Scripts\python.exe cli.py trend --check "Forgotten NASA engineers" --lang en

# 3. Buka Studio Web UI (port 8766) -> tab Trend Research
.\run.bat
```
