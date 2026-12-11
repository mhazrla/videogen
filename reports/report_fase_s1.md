# Laporan Penyelesaian Fase S1: Pondasi Studio, Multi-Gemini Key Pool, & Persistent JobManager

- **Status:** SELESAI (Lulus Uji Mandiri)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **S1.1 — Dependensi & Keamanan:** `flask` dan `waitress` ditambahkan ke `requirements.txt` dan terpasang di `.venv`; `data/` dan `gemini_keys.json` ditambahkan ke `.gitignore`.
- [x] **S1.2 — Config & Multi-Key Pool (`studio/config.py`, `studio/gemini_pool.py`, `src/llm_client.py`):**
  - CRUD multi-key Gemini bernama di `data/gemini_keys.json` dengan masking otomatis (`AIza...7890`) di seluruh response API.
  - Routing *Priority Failover* dan *Round-Robin*, cooldown otomatis 60 detik pada `429/5xx/timeout`, skip key tidak valid pada `401/403`, *Model Fallback* pada `404`, dan *Live Key Health Test*.
  - `src/llm_client.py` memprioritaskan `studio/gemini_pool.py` dengan fallback aman ke `.env` (`GEMINI_API_KEY`) atau Ollama lokal.
- [x] **S1.3 — Persistent JobManager (`studio/jobs.py`):** Eksekusi background job (`queued`, `running`, `completed`, `failed`), live log polling, persistensi di `data/jobs.json`, serta pemulihan job terputus saat restart.
- [x] **S1.4 — Server, CLI, & SPA Shell (`DESIGN.md`, `server.py`, `cli.py`, `run.bat`, `web/`):**
  - Waitress WSGI + Flask REST API + SPA Vanilla JS (Dark/Light toggle, Persistent Background Job Drawer, dan tab Settings & API Keys).
  - Launcher `run.bat` dan CLI `cli.py serve --port 8765 --open`.

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `requirements.txt` | Ditambahkan `flask>=3.0.0` dan `waitress>=3.0.0` |
| `.gitignore` | Ditambahkan `data/` dan `gemini_keys.json` |
| `DESIGN.md` | Spesifikasi desain WCAG AA (Dark & Light theme, semantic tokens, layout) |
| `studio/__init__.py` | Inisialisasi package backend `studio` |
| `studio/config.py` | CRUD multi-key Gemini (masked), pengaturan routing/model, dan path `data/` |
| `studio/gemini_pool.py` | Pool multi-key Gemini (Priority Failover, Round-Robin, cooldown 60s, health test) |
| `studio/jobs.py` | Persistent `JobManager` (`data/jobs.json`) + `JobContext` live logging |
| `src/llm_client.py` | Integrasi `studio.gemini_pool` dengan fallback ke `.env` / Ollama |
| `server.py` | Flask + Waitress HTTP server & REST API (`/api/health`, `/api/settings`, `/api/keys/*`, `/api/jobs/*`) |
| `cli.py` | Unified CLI (`serve --host --port --open`) |
| `run.bat` | Launcher Windows untuk menjalankan `cli.py serve --port 8765 --open` |
| `web/index.html`, `tokens.css`, `styles.css`, `app.js`, `modules/settings.js` | SPA Vanilla JS lengkap dengan Dark/Light toggle, Job Drawer, dan Settings & API Keys |
| `tests/test_fase_s1.py` | Suite `unittest` untuk Config, GeminiPool, JobManager, Server API, & backward compatibility |
| `reports/report_fase_s1.md` | Laporan hasil penyelesaian dan pengujian Fase S1 |

---

## 3. Bukti Pengujian

### A. Unit & Integration Tests (`python -m unittest discover -s tests -v`)
```text
test_backward_compatibility_ep00_brief (test_fase_s1.TestFaseS1.test_backward_compatibility_ep00_brief) ... ok
test_flask_api_never_leaks_raw_keys (test_fase_s1.TestFaseS1.test_flask_api_never_leaks_raw_keys) ... ok
test_job_manager_persistence_and_restart_recovery (test_fase_s1.TestFaseS1.test_job_manager_persistence_and_restart_recovery) ... ok
test_key_crud_and_masking (test_fase_s1.TestFaseS1.test_key_crud_and_masking) ... ok
test_pool_failover_cooldown_invalid_and_model_fallback (test_fase_s1.TestFaseS1.test_pool_failover_cooldown_invalid_and_model_fallback) ... ok
test_pool_round_robin (test_fase_s1.TestFaseS1.test_pool_round_robin) ... ok

----------------------------------------------------------------------
Ran 6 tests in 0.340s

OK
```

### B. Uji Backward Compatibility (`00a_generate_script.py` pada `ep00_smoke_test`)
```text
10:45:13 [INFO] Idempotent skip: outline.json and narasi.txt already exist and are valid.
```

### C. Uji Live Server Waitress (`cli.py serve`)
```text
Waitress Health OK: {"active_jobs":0,"keys_configured":0,"ok":true,"service":"videogen-studio-workbench"}
SPA StatusCode: 200
```

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
1. **File `src/` selain `llm_client.py` sempat tidak ditemukan di direktori kerja saat awal S1:** `src/schemas.py`, `src/overlay_builder.py`, dan `src/fetchers/` tidak ada di `src/`.
   - **Solusi:** Dipulihkan langsung dari arsip terverifikasi `reports/deliverable_fase_0.zip`, `deliverable_fase_2.zip`, `deliverable_fase_3.zip`, dan `deliverable_fase_4.zip` sehingga seluruh 10 modul `src/` kembali utuh.
2. **Port `8765` sudah dipakai layanan lain di mesin lokal saat uji probe:** Permintaan ke `127.0.0.1:8765` mengembalikan `{"detail":"Not Found"}` dari proses lain.
   - **Solusi:** Uji live Waitress dilakukan di port `8766` (`cli.py serve --port 8766`) dan berjalan sukses `200 OK`. Jika port `8765` sedang dipakai oleh aplikasi lain (mis. `adobe-stock-studio`), gunakan `python cli.py serve --port 8766 --open`.

---

## 5. Panduan Verifikasi Manual di PowerShell / Browser
```powershell
# 1. Jalankan unit test
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 2. Jalankan Studio Web UI (gunakan --port 8766 jika 8765 dipakai aplikasi lain)
.\.venv\Scripts\python.exe cli.py serve --port 8766 --open
```
Di browser:
1. Buka tab **Settings & API Keys**, tambahkan Gemini API Key, klik **Test Health**.
2. Coba tombol **Light Mode / Dark Mode** di pojok kanan atas dan klik **Background Jobs** di bagian bawah layar.
