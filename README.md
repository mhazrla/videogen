# Videogen Documentary Studio Workbench (Zero-Subscription)

Sistem produksi video dokumenter otomatis berbasis Python, OpenCLIP, `faster-whisper`, `edge-tts`, FFmpeg, serta **Studio Workbench** (Web UI lokal + Unified CLI + Multi-Gemini Key Pool). Mendukung format **YouTube Main (Landscape 16:9 `1920x1080`)** dan **YouTube Shorts (Portrait 9:16 `1080x1920`)**.

---

## 1. Menjalankan Studio Web UI (`run.bat`)
Klik dua kali **`run.bat`** atau jalankan dari PowerShell:
```powershell
.\run.bat
```
Server Waitress otomatis berjalan di `http://127.0.0.1:8766/` dan membuka browser dengan 6 tab utama:
1. **Settings & API Keys:** Kelola banyak Gemini API Key bernama (`data/gemini_keys.json`, selalu *masked*), mode *Priority Failover* / *Round-Robin*, cooldown 60s (`429/5xx`), *Model Fallback*, dan *Live Health Test*.
2. **Trend Research:** Riset niche hybrid (YouTube Autocomplete publik + Kalender Sejarah 1–3 bulan + Skor CTR & ketersediaan arsip Wikimedia/Prelinger) + **1-Click Send to Brief Studio**.
3. **Brief Studio:** Preset gaya bawaan & custom, *Reference Style Analyzer*, pemilih **Upload Target** (`youtube_main` vs `youtube_shorts`) & **Canvas** (`landscape` vs `portrait`), *Voice Preview* `edge-tts`, generator `brief.json`, dan *Thumbnail Prompt Generator*.
4. **Workflow:** Orkestrasi 6 tahap dengan jeda Checkpoint (`00a` editor inline `narasi.txt`, `02` review storyboard), live log di **Background Job Drawer**, serta pemutar preview `vo.wav` & `final_output.mp4`.
5. **Storyboard & Assets:** Review semua beat `visual_plan.json`, **Swap Asset** dari `vault/media/`, ubah `motion_effect`, dan upload font `.ttf`/`.otf` ke `assets/fonts/` atau BGM ke `assets/bgm/`.
6. **YouTube Packaging:** Generator Judul CTR, Deskripsi SEO + **Auto-Chapter Timestamps** + **Atribusi Publik Domain**, Tags (<= 500 karakter), Pinned Comment, dan *Monetization Compliance Checklist*.

---

## 2. Unified CLI (`cli.py`)
Seluruh modul Studio juga dapat dijalankan langsung via CLI:
```powershell
# 1. Jalankan Web UI
.\.venv\Scripts\python.exe cli.py serve --port 8766 --open

# 2. Riset Topik & Niche Checker
.\.venv\Scripts\python.exe cli.py trend --seed "Apollo 11" --lang en --target both
.\.venv\Scripts\python.exe cli.py trend --check "Cold War submarines" --lang en

# 3. Buat Brief & Thumbnail Prompts
.\.venv\Scripts\python.exe cli.py brief --topic "The 1202 Alarm of Apollo 11" --target youtube_shorts --canvas portrait --preset shorts_micro_history --create-episode

# 4. Jalankan Pipeline (mendukung -start-from, -stop-after, -force, -clean-work)
.\.venv\Scripts\python.exe cli.py run --episode episodes/ep02_shorts_test --start-from 00b

# 5. Generate YouTube Upload Package
.\.venv\Scripts\python.exe cli.py package --episode episodes/ep02_shorts_test
```

---

## 3. Mode Headless PowerShell (`run_episode.ps1`)
Untuk produksi harian tanpa membuka Web UI:
```powershell
.\run_episode.ps1 -EpisodeDir episodes/ep01_produksi
.\run_episode.ps1 -EpisodeDir episodes/ep01_produksi -StartFrom 02 -Force
.\run_episode.ps1 -EpisodeDir episodes/ep01_produksi -CleanWork
```

---

## 4. Production-to-Upload Workflow (YouTube Main)

### A. Produksi Rutin Episode Baru (`ep02`+)
1. **Generate Naskah, VO, SRT, Aset, & Storyboard (`00a` → `02`):**
   ```powershell
   .\.venv\Scripts\python.exe cli.py run --episode episodes/<episode_id> --stop-after 02
   ```
   Tahap ini otomatis mengeksekusi naskah (`00a`), VO + jeda bab `2.0s` + `work/chapter_timestamps.json` (`00b`), Whisper SRT (`00c`), fetch & filter aset (`01a`–`01b`), serta matcher + Vision QC grid `3×2` (`02`).
2. **Review Cepat Storyboard (~2 menit):**
   - Buka Web UI (`run.bat`) → tab **Storyboard & Assets**.
   - Periksa hanya beat berstatus `flagged` (jika ada), lakukan *swap* manual via dropdown, lalu klik **Simpan Beat**.
   - Verifikasi 5 titik transisi chapter di `visual_plan.json` sudah dimulai bersih tepat pada kata pertama tiap bab.
3. **Render Final (`03` → `04`):**
   ```powershell
   .\.venv\Scripts\python.exe cli.py run --episode episodes/<episode_id> --start-from 03
   ```
   *(Jika hanya mengganti 1–2 beat manual setelah render selesai, hapus file `beat_XXX.mp4` terkait saja lalu jalankan `03_compose_beats.py` tanpa `--force` dan lanjut `04_assemble_video.py --force`.)*
4. **Generate Packaging:**
   - Buka tab **YouTube Packaging** → klik **Generate Upload Package**.
   - Pastikan durasi, chapter timestamps, tags (`350–480/500` chars), dan daftar atribusi `CC BY-SA` sudah sinkron dengan render terbaru.

### B. Warm-Up Channel, Compliance & Upload Checklist YouTube Studio
1. **Warm-Up Akun Baru (Khusus Channel Baru, 1–2 Hari):**
   - Gunakan akun Brand Account secara wajar sebelum upload perdana: tonton beberapa video dan *subscribe* 3–5 channel se-niche (*Practical Engineering*, *Real Engineering*, *Mustard*, *Animagraffs*) agar sistem anti-spam mengenali pola pengguna normal.
   - Pastikan verifikasi **Intermediate Features** (nomor HP → buka *custom thumbnail*) dan **Advanced Features** (video wajah/KTP → buka *pinned comment* & tautan) sudah aktif.
2. **Upload Video & Metadata (`final_output.mp4`):**
   - Upload `final_output.mp4` dengan visibilitas awal **Unlisted**.
   - Tempel **Judul**, **Deskripsi SEO + Chapters + Archival Credits**, dan **Tags** dari `youtube_package.json` (cek sekilas jika ada typo kata).
   - Unggah **Thumbnail 16:9** (pastikan teks & siluet terbaca di ukuran pratinjau mobile ~150px).
3. **Pengaturan Compliance & Elemen Video:**
   - **Category:** `Science & Technology` (atau `Education`).
   - **Video & Metadata Language:** `English (United States)`.
   - **Altered or synthetic content:** Pilih **Yes** (aman untuk YPP/monetisasi dan menghindari risiko kebijakan VO AI).
   - **Subtitles:** Unggah file `narasi.srt` sebagai **English (United States)** untuk akurasi CC dan indeksasi SEO.
   - **End Screen:** Pasang kartu *Subscribe* / *Best for viewer* pada 20 detik terakhir video (pastikan tidak menutupi *stat callout*).
4. **Verifikasi Akhir & Publikasi:**
   - Tunggu ~15 menit dalam status **Unlisted** hingga pemrosesan HD 1080p tuntas dan tab **Checks (Copyright)** berstatus hijau.
   - Ubah ke **Public** atau **Schedule** pada jam prime time audiens AS/Eropa (`20:00–23:00 WIB`).
   - Segera tempel **Pinned Comment** dari `youtube_package.json` tepat setelah video tayang.
