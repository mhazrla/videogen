# Laporan Penyelesaian Fase S8: Cinematic Auto-Polish Engine (Zero-CapCut Edition)

- **Status:** SELESAI (Lulus 33/33 Unittest S1–S8 & Live Render Zero-CapCut)
- **Tanggal Penyelesaian:** 2026-12-12

---

## 1. Checklist Tugas
- [x] **S8.1 — Perluasan Skema Backward-Compatible (`src/schemas.py` & `assets/sfx/`):**
  - Menambahkan 8 field opsional pada `BriefConfig` (`show_archive_badge`, `show_chapter_lower_third`, `chapter_transition_style`, `color_grade_preset`, `enable_hook_pacing`, `enable_stat_callouts`, `enable_auto_sfx`, `enable_room_tone_fallback`) serta `camera_motion` & `stat_callout` pada `VisualBeat`.
  - Membuat folder `assets/sfx/.gitkeep`.
- [x] **S8.2 — Modul Auto-Polish & Foley Non-Musik (`src/cinematic_polish.py`):**
  - `extract_stat_callouts()`, `render_stat_callout_png()`, `render_chapter_title_card_png()`, `get_color_grade_vf()` (`engineering_slate`, `documentary_warm`, `archival_film`), serta `ensure_starter_sfx()` (3 file WAV filtered-noise non-musik: `whoosh_soft.wav`, `chapter_thud.wav`, `stat_tick.wav`).
- [x] **S8.3 — Perbaikan Klip Nyasar, Hook Pacing, & Variasi Kamera (`02_visual_matcher.py`):**
  - `MIN_VIDEO_SIMILARITY = 0.22` + *topic affinity scoring* (mencegah klip video tak relevan dipaksa masuk saat *rhythm switch*, tercatat di `Low-Sim Video Skips`).
  - *Dynamic Hook Pacing* (2.5–3.8s pada 45 detik pertama -> 5.0–8.5s sesudahnya).
  - Rotasi 5 profil `camera_motion` (`zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `static_hold`) + rencana `stat_callout`.
- [x] **S8.4 — Renderer & Audio Assembler Non-Musik (`03_compose_beats.py` & `04_assemble_video.py`):**
  - `03_compose_beats.py`: Mendukung `show_archive_badge=False`, `chapter_transition_style="clean_title_card"` (zero-drift 1.6s fade), `stat_callout` fade, 5 profil `camera_motion`, dan `color_grade_preset`.
  - `04_assemble_video.py`: Room tone non-musik `-34dB` (`anoisesrc=color=brown`) saat `assets/ambient/` kosong + penjadwalan Auto Foley SFX (`adelay`, `amix normalize=0`, `alimiter`).
- [x] **S8.5 — Integrasi Studio Workbench (`briefs.py`, `storyboard.py`, `packaging.py`, `server.py`, `cli.py`, `web/`):**
  - Preset `halal_mega_engineering` & `halal_islamic_science` diperbarui ke mode Zero-CapCut.
  - Manajemen aset `"sfx"` (`assets/sfx/`), compliance checklist Auto-Polish, flag CLI S8, dan kontrol UI lengkap di `brief_studio.js` & `storyboard.js`.

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `assets/sfx/.gitkeep` | Folder khusus SFX foley non-musik |
| `src/schemas.py` | Penambahan 8 field S8 pada `BriefConfig` + `camera_motion` & `stat_callout` pada `VisualBeat` |
| `src/cinematic_polish.py` | Stat Callout extractor, Pillow Title Card & Stat PNG renderer, Color Grade VF, & Starter Foley WAVs |
| `scripts/02_visual_matcher.py` | Fix klip nyasar (`MIN_VIDEO_SIMILARITY=0.22`), Hook Pacing 45s, rotasi `camera_motion`, & `stat_callout` |
| `scripts/03_compose_beats.py` | Renderer 5 profil kamera, Color Grade konsisten, Clean Title Card (zero-drift), & Stat Callout |
| `scripts/04_assemble_video.py` | Room tone fallback `-34dB` + Auto Foley SFX (`adelay`, `amix normalize=0`, `alimiter`) |
| `studio/briefs.py`, `storyboard.py`, `packaging.py` | Preset Zero-CapCut, aset `sfx`, & compliance check S8 |
| `server.py`, `cli.py` | Dukungan S8 di API `/api/briefs/generate`, `/api/assets`, & `cli.py brief` |
| `web/modules/brief_studio.js`, `storyboard.js` | Panel UI Cinematic Auto-Polish, badge `Motion`/`Stat`, & upload SFX |
| `tests/test_fase_s8.py`, `tests/test_fase_s7.py` | Suite `unittest` Fase S8 (dan penyesuaian asersi preset S7) |
| `episodes/ep05_zero_capcut_test/brief.json`, `work/pacing_report.txt`, `work/proof_*.png` | Artefak uji live Zero-CapCut |
| `reports/report_fase_s8.md` | Laporan hasil penyelesaian dan pengujian Fase S8 |

---

## 3. Bukti Pengujian

### A. Suite Test Penuh S1–S8 (`python -m unittest discover -s tests -v`)
```text
Ran 33 tests in 15.049s

OK
```

### B. Isi `episodes/ep05_zero_capcut_test/work/pacing_report.txt`
```text
PACING REPORT — ep05_zero_capcut_test
================================================
Total Duration       : 61.556s
Total Beats          : 13
Photo Beats          : 9 (69.2%)
Video Beats          : 4 (30.8%)
Avg Cosine Similarity: 0.2363
Unique Photos Used   : 9 (0 intra-episode repeats)
Anti-Repeat Skips    : 154
Low-Sim Video Skips  : 338
Rhythm Video Switches: 1
Guardrail Mode       : objects_only (strict)
Guardrail Skips      : 6
CLIP Cache Hits      : 104 | Newly Indexed: 0
Execution Time       : 3.79s
```

### C. Stat Callouts, SFX Cues, & `ffprobe` (`episodes/ep05_zero_capcut_test/final_output.mp4`)
- **Stat Callouts terdeteksi:**
  1. Beat #1 (`0.00s`, offset `0.35s`, durasi `3.0s`): `1961` (`HISTORICAL MILESTONE`)
  2. Beat #9 (`33.37s`, offset `0.35s`, durasi `3.0s`): `1 ENGINES` (`STOOD READY PERFORM`)
- **SFX Cues terpasang:** `4 cues` (`chapter_thud.wav` di 0ms, `whoosh_soft.wav` di transisi bab 2, dan `stat_tick.wav` pada Beat #1 & #9) + *warm room tone* `-34dB`.
- **Output `ffprobe` (`final_output.mp4` vs `vo.wav` `61.556s`):**
  ```json
  {
      "streams": [
          { "codec_name": "h264", "width": 1920, "height": 1080, "pix_fmt": "yuv420p", "r_frame_rate": "30/1" },
          { "codec_name": "aac", "sample_rate": "48000", "channels": 2 }
      ],
      "format": { "duration": "61.566000", "size": "27862634", "bit_rate": "3620522" }
  }
  ```
- **Frame Bukti Visual:** `episodes/ep05_zero_capcut_test/work/proof_chapter_card.png` (588 KB) & `episodes/ep05_zero_capcut_test/work/proof_stat_callout.png` (216 KB).

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
- **Nama opsi filter `colorbalance` di FFmpeg (`ms` vs `gm`):** Pada uji awal `test_fase_s8.py`, FFmpeg menolak opsi `ms=-0.01` pada filter `colorbalance`.
  - **Solusi:** Mengganti menjadi `gm=-0.01` (green midtones) di `src/cinematic_polish.py`; seluruh 33 unit test dan render live `ep05` berjalan mulus.

---

## 5. Panduan Re-Render Episode Lama ke Mode Zero-CapCut
Untuk meningkatkan episode lama (`ep00`–`ep04`) ke kualitas Zero-CapCut tanpa mengulang VO/SRT:
1. Tambahkan field berikut ke `episodes/<ep>/brief.json`:
   ```json
   "show_archive_badge": false,
   "chapter_transition_style": "clean_title_card",
   "color_grade_preset": "engineering_slate",
   "enable_hook_pacing": true,
   "enable_stat_callouts": true,
   "enable_auto_sfx": true,
   "audio_mode": "ambient_sfx"
   ```
2. Jalankan ulang mulai dari matcher (`02`) hingga assembly (`04`):
   ```powershell
   .\run_episode.ps1 -EpisodeDir episodes/<ep> -StartFrom 02 -Force
   ```
