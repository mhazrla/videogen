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
