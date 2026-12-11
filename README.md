# Automated Documentary Video Pipeline (Zero-Subscription)

Sistem produksi video dokumenter 1080p 30fps otomatis berbasis Python, OpenCLIP, `faster-whisper`, `edge-tts`, FFmpeg, dan Windows PowerShell. Setelah setup awal, seluruh produksi harian dijalankan **100% dari PowerShell tanpa kuota AI berbayar**.

---

## 1. Persiapan Awal (Sekali Saja)
1. Salin `.env.example` menjadi `.env`, lalu isi `GEMINI_API_KEY` (atau set `LLM_PROVIDER=ollama` jika memakai Ollama lokal).
2. *(Opsional)* Tambahkan file font `.ttf`/`.otf` bebas lisensi komersial ke `assets/fonts/` (jika kosong, otomatis memakai font sistem Windows).
3. *(Opsional)* Tambahkan 3–5 file musik latar ambient bebas royalti (`.mp3`/`.wav`) ke `assets/bgm/` (otomatis di-loop pada volume `-24 dB` dengan fade-in/out 2 detik).

---

## 2. Produksi Episode Baru (Harian via PowerShell)

### Langkah 1: Buat Folder Episode & `brief.json`
Buat folder baru di `episodes/`, misalnya `episodes/ep02_sejarah_satelit/`, lalu salin `episodes/ep00_smoke_test/brief.json` dan sesuaikan isinya (`episode_id`, `title`, `topic`, `target_duration_minutes`, `era_context`, `search_era_keywords`).

### Langkah 2: Jalankan Pipeline dengan Satu Perintah
```powershell
.\run_episode.ps1 -EpisodeDir episodes/ep02_sejarah_satelit
```
Skrip otomatis menjalankan seluruh tahapan (`00a` → `04`), mencatat durasi ke `pipeline.log`, dan menghasilkan `final_output.mp4`.

---

## 3. Opsi Lanjutan (`-StartFrom`, `-Force`, `-CleanWork`)

### A. Edit Manual Naskah atau Storyboard Lalu Lanjutkan
- **Mengedit `narasi.txt` secara manual:** Setelah `00a` selesai, edit `episodes/<ep>/narasi.txt`, lalu render ulang VO hingga video final:
  ```powershell
  .\run_episode.ps1 -EpisodeDir episodes/ep02_sejarah_satelit -StartFrom 00b -Force
  ```
- **Mengedit `visual_plan.json` secara manual:** Buka `episodes/<ep>/work/storyboard_preview.html` di browser untuk meninjau kecocokan visual. Jika Anda mengganti aset atau efek gerak di `visual_plan.json`, lanjutkan render klip dan perakitan:
  ```powershell
  .\run_episode.ps1 -EpisodeDir episodes/ep02_sejarah_satelit -StartFrom 03 -Force
  ```

### B. Membersihkan Klip Sementara (`-CleanWork`)
Tambahkan `-CleanWork` untuk otomatis menghapus `work/beat_*.mp4` dan `work/video_only.mp4` setelah `final_output.mp4` terverifikasi valid via `ffprobe`:
```powershell
.\run_episode.ps1 -EpisodeDir episodes/ep02_sejarah_satelit -CleanWork
```
