# Laporan Penyelesaian Fase S6: Integrasi Gemini TTS (Dual-Provider, 30 Voices, Multi-Speaker, & Vocal Tags)

- **Status:** SELESAI (Lulus Uji Mandiri & Live Gemini 3.8 Flash TTS)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **S6.1 — Konfigurasi & Multi-Key Pool (`studio/config.py`, `studio/gemini_pool.py`, `.env.example`):**
  - Menambahkan `GEMINI_TTS_MODEL=gemini-3.8-flash-tts` di `.env.example` dan `gemini_tts_model` di `studio/config.py` (dapat diubah dari UI Settings).
  - Menyimpan katalog lengkap **30 suara prebuilt Gemini** (14 Female + 16 Male), 9 vocal tags valid, dan 3 preset *speaking style*.
  - Menambahkan `generate_tts_pcm(...)` & `pcm_to_wav_bytes(...)` (`wave` 24kHz 16-bit mono) dengan failover Multi-Key Pool, cooldown 60s (`429/5xx`), skip `401/403`, serta dukungan `speechConfig` single-speaker & multi-speaker (`speechMetadata.speaker`).
- [x] **S6.2 — Parser Transkrip & Sanitasi (`src/tts_parser.py`):**
  - `parse_script_turns()`, `chunk_turns_for_gemini(max_chars=4500)`, dan `strip_tts_markup()` untuk membersihkan label speaker & vocal tags bagi `edge-tts`.
- [x] **S6.3 — Perluasan Skema & Pipeline Engine (`src/schemas.py`, `00a`, `00b`):**
  - `BriefConfig` diperluas backward-compatible (`tts_provider`, `tts_mode`, `tts_style`, `speaker_voices`, `enable_vocal_tags`, `tts_fallback_edge`).
  - `00a_generate_script.py` mendukung format `Speaker 1:` / `Speaker 2:` dan vocal tags saat `gemini_tts` aktif.
  - `00b_generate_vo.py` mendukung `--provider edge_tts|gemini_tts`, normalisasi `loudnorm=I=-14:TP=-1.5:LRA=11` ke 48kHz mono PCM, serta fallback otomatis ke `edge-tts` + `strip_tts_markup()`.
- [x] **S6.4 — Integrasi Studio Workbench (`studio/briefs.py`, `server.py`, `cli.py`, `web/`):**
  - `/api/briefs/voices` mengembalikan katalog `edge_tts` + 30 suara `gemini_tts` + vocal tags + style presets.
  - `/api/briefs/voice-preview` mendukung `edge_tts` (MP3) & `gemini_tts` (WAV).
  - `cli.py brief` mendukung `--tts-provider`, `--tts-mode`, `--tts-style`, `--vocal-tags`.
  - UI `brief_studio.js` & `settings.js` diperbarui lengkap.

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `.env.example` | Ditambahkan `GEMINI_TTS_MODEL=gemini-3.8-flash-tts` |
| `studio/config.py` | `gemini_tts_model`, katalog 30 suara Gemini (14F/16M), `GEMINI_VOCAL_TAGS`, `TTS_STYLE_PRESETS` |
| `studio/gemini_pool.py` | `generate_tts_pcm()` (single & multi-speaker `speechMetadata`) dan `pcm_to_wav_bytes()` |
| `src/tts_parser.py` | `parse_script_turns()`, `chunk_turns_for_gemini()`, dan `strip_tts_markup()` |
| `src/schemas.py` | Field opsional Gemini TTS pada `BriefConfig` (backward-compatible) |
| `scripts/00a_generate_script.py` | Dukungan naskah 2-pembicara (`Speaker 1:`/`2:`) & vocal tags untuk `gemini_tts` |
| `scripts/00b_generate_vo.py` | Dual-provider VO (`gemini_tts` & `edge_tts`) + fallback otomatis + `loudnorm` -14 LUFS |
| `studio/briefs.py`, `server.py`, `cli.py` | Katalog suara, preview dual-provider, & argumen CLI TTS |
| `web/modules/brief_studio.js`, `settings.js` | UI pemilih provider TTS, 30 suara, mode dialog, speaking style, vocal tags, & setting model TTS |
| `tests/test_fase_s6.py` | Unit & integration tests Fase S6 |
| `episodes/ep03_gemini_tts_test/brief.json`, `narasi.txt`, `narasi.srt` | Artefak uji live Gemini 3.8 Flash TTS |
| `reports/report_fase_s6.md` | Laporan hasil penyelesaian dan pengujian Fase S6 |

---

## 3. Bukti Pengujian

### A. Suite Test Penuh S1–S6 (`python -m unittest discover -s tests -v`)
```text
Ran 26 tests in 10.910s

OK
```

### B. Uji Live Gemini 3.8 Flash TTS (`episodes/ep03_gemini_tts_test`)
- **Log Eksekusi Live:**
  ```text
  21:47:36 [INFO] Synthesizing Gemini TTS chunk 1 (773 chars, mode=dialogue)...
  21:47:51 [INFO] Saved normalized vo.wav at D:\Project\videogen\episodes\ep03_gemini_tts_test\vo.wav
  21:48:14 [INFO] Saved narasi.srt (11 subtitle blocks from 102 words, audio=40.27s).
  ```
- **Output `ffprobe` pada `episodes/ep03_gemini_tts_test/vo.wav`:**
  ```json
  {
      "streams": [
          {
              "codec_name": "pcm_s16le",
              "sample_rate": "48000",
              "channels": 1
          }
      ],
      "format": {
          "duration": "40.271667",
          "size": "3866158"
      }
  }
  ```
- **Cuplikan `episodes/ep03_gemini_tts_test/narasi.txt` (Dialog + Vocal Tags):**
  ```text
  Speaker 1: Three minutes from the lunar surface, Apollo Eleven was seconds away from an immediate abort.

  Speaker 2: Program alarm. <breath> It's a twelve-zero-two.
  ```
- **Cuplikan `episodes/ep03_gemini_tts_test/narasi.srt` (Bersih tanpa label `Speaker 1/2` maupun vocal tags):**
  ```srt
  1
  00:00:00,000 --> 00:00:04,020
  Three minutes from the lunar surface, Apollo 11 was seconds away from

  2
  00:00:04,020 --> 00:00:06,280
  an immediate abort. Program Alarm.
  ```

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
- **Format Multi-Speaker Gemini 3.8 Flash TTS (`400 INVALID_ARGUMENT`):** Pada uji live pertama, API mengembalikan pesan `"Multi-speaker generation requests must specify speech_metadata.speaker for each text part in the contents"`, yang otomatis memicu mekanisme fallback ke `edge-tts` dengan sukses.
  - **Solusi:** Memperbarui `generate_tts_pcm()` di `studio/gemini_pool.py` agar memecah giliran dialog via `parse_script_turns()` menjadi array `parts` terstruktur dengan `speechMetadata: {"speaker": ...}`. Setelah perbaikan, uji ulang `00b_generate_vo.py` dengan `gemini-3.8-flash-tts` berhasil langsung merender audio 2-pembicara (`40.27s`, exit code `0`).

---

## 5. Panduan Verifikasi Manual di PowerShell / Browser
```powershell
# 1. Jalankan seluruh suite test (S1–S6)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 2. Putar audio hasil live Gemini 3.8 Flash TTS
Start-Process episodes/ep03_gemini_tts_test/vo.wav

# 3. Buka Studio Web UI -> tab Brief Studio & Settings
.\run.bat
```
