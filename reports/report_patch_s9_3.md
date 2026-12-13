# Laporan PATCH S9.3 — Post-Render Audit Fixes & Stability Hardening

**Status:** Selesai & Lulus Pengujian Penuh  
**Tanggal:** 2026-12-13  

## Ringkasan Perbaikan
1. **Sinkronisasi & Durasi Chapter Title Card (`00b_generate_vo.py`, `02_visual_matcher.py`, `03_compose_beats.py`, `src/cinematic_polish.py`):**
   - `compute_chapter_boundaries()` kini menyelaraskan awal setiap bab ke timestamp aktual kalimat pembuka bab pada `narasi.srt` (bukan estimasi proporsional kata).
   - Durasi `clean_title_card` diperpanjang menjadi `2.7 detik` (`fade-in 0.35s`, `hold 1.9s`, `fade-out 0.45s`), dan `extract_stat_callouts()` menggeser offset awal ke `2.9s` bila berada di beat awal bab.
   - `CHAPTER_PAUSE_SEC` pada `00b_generate_vo.py` dinaikkan menjadi `2.0 detik` untuk memberi jeda hening alami antar-bab pada episode baru.
2. **Vision QC `3x2` + Filter Lokasi/Iklim + Strict Second-Pass Swap (`src/vision_qc.py`):**
   - Grid contact sheet ditingkatkan dari `4x3` (`320x180`/sel) menjadi **`3x2` (`640x360`/sel, total `1920x720`)**.
   - Prompt Vision QC kini menyertakan `brief.title`, `brief.topic`, dan `brief.era_context` beserta aturan ketat **Geographic, Climate & Era Fidelity** dan **Strict `objects_only`**.
   - Retry pass & final sweep menjamin 0 aset `session_blacklisted` tersisa sebagai `final_asset` (memanfaatkan `candidate_backups` hingga 10 kandidat + `_pick_vault_fallback`).
3. **Proteksi HTTP `429` `wikimedia_video` & Preserve `.meta.json` (`src/pd_fetchers.py`, `scripts/01a_fetch_assets.py`, `src/fetchers/base.py`):**
   - `wikimedia_video` dibatasi maksimal 4 query per run, jeda `2.0s` per request, backoff membaca `Retry-After` (maks 2 retry per query), cooldown `10s` setelah Wikimedia gambar, dan berhenti bersih bila 2 query berturut-turut terkena `429`.
   - `save_metadata()` di `src/fetchers/base.py` kini selalu mempertahankan `vision_flags`, `vision_has_human`, dan union `source_episodes` dari `.meta.json` lama.
4. **Thumbnail `.mp4` Storyboard & QC Badges (`studio/storyboard.py`, `server.py`, `web/modules/storyboard.js`):**
   - `_ensure_asset_thumbnail()` menggunakan **FFmpeg** langsung (`-ss <t> -frames:v 1 -vf scale=480:-2`, fallback `-ss 0`) dan memverifikasi ukuran output `> 0 bytes`.
   - `/api/media/episode/<ep>/<rel_path>` menormalkan backslash Windows dan menyajikan JPEG dengan `mimetype="image/jpeg"`.
   - `/api/storyboard/<ep>` selalu menyertakan `vision_qc_status` & `vision_qc_note` untuk badge UI.

## Hasil Unittest (`python -m unittest discover -s tests -v`)
```text
Ran 47 tests in 18.740s

OK
```
(Exit code `0`, seluruh 47/47 test Fase S1–S9 lulus).
