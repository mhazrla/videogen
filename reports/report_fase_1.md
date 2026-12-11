# Laporan Penyelesaian Fase 1: Pipeline Konten — Narasi, VO, & Subtitle

- **Status:** SELESAI (Lulus Uji Mandiri)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **T1.1 — Abstraksi LLM (`src/llm_client.py`):** Mendukung Google Gemini API (`google-genai`, default `gemini-3.5-flash-lite`) dan fallback otomatis ke Ollama lokal berdasarkan `LLM_PROVIDER` di `.env`.
- [x] **T1.2 — Generator Naskah (`scripts/00a_generate_script.py`):** Menghasilkan `outline.json` (2 bab, 4 `visual_keywords` per bab) lalu menulis `narasi.txt` (254 kata) secara berurutan dengan konteks bab sebelumnya, bebas markdown/judul bab/catatan panggung/klise AI.
- [x] **T1.3 — Generator Voice-Over (`scripts/00b_generate_vo.py`):** Memecah `narasi.txt` per paragraf (maks 1.500 karakter), merender via `edge-tts` (`en-US-AndrewNeural`) dengan retry, menyisipkan jeda hening `0.5s` antar paragraf & `1.2s` antar bab, serta menormalisasi loudness (`loudnorm=I=-14:TP=-1.5:LRA=11`) menjadi `vo.wav` (durasi **101.968 detik** / 01:41.97).
- [x] **T1.4 — Generator Subtitle (`scripts/00c_generate_srt.py`):** Transkripsi `vo.wav` dengan `faster-whisper` (`small`, `cpu`, `int8`, `word_timestamps=True`) menjadi `narasi.srt` berisi **24 blok subtitle** (8–12 kata per blok, 255 kata terdeteksi).

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `src/llm_client.py` | Abstraksi klien LLM (Gemini API & Ollama lokal) dengan mekanisme retry |
| `scripts/00a_generate_script.py` | Generator `outline.json` dan `narasi.txt` bersih siap baca VO |
| `scripts/00b_generate_vo.py` | Generator `vo.wav` via `edge-tts` + jeda hening + FFmpeg `loudnorm` -14 LUFS |
| `scripts/00c_generate_srt.py` | Generator `narasi.srt` via `faster-whisper` (`word_timestamps=True`, 8–12 kata/blok) |
| `.env.example` | Diperbarui default `GEMINI_MODEL=gemini-3.5-flash-lite` |
| `episodes/ep00_smoke_test/outline.json` | Output outline 2 bab hasil uji Fase 1 |
| `episodes/ep00_smoke_test/narasi.txt` | Output naskah bersih 254 kata hasil uji Fase 1 |
| `episodes/ep00_smoke_test/narasi.srt` | Output 24 blok subtitle sinkron hasil uji Fase 1 |
| `reports/report_fase_1.md` | Laporan hasil penyelesaian dan pengujian Fase 1 |

---

## 3. Cuplikan Hasil & Bukti Pengujian

### A. Cuplikan `narasi.txt` (254 kata, bersih tanpa markdown/klise)
> Before the humming mainframes of the Apollo program ever lit up a console, the arithmetic of the cosmos was solved by hand. In the drafty rooms of Langley and the annexes of Cape Kennedy, rows of mathematicians worked through differential equations with sharpened pencils and desktop mechanical calculators. These human computers were predominantly women, recruited from university mathematics departments during the Second World War and retained as NASA raced to catch the Soviet Union in orbit.

### B. Durasi & Spesifikasi `vo.wav`
- Perintah cek: `ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 episodes/ep00_smoke_test/vo.wav`
- Hasil: **`101.968000` detik** (48kHz mono PCM, ternormalisasi `loudnorm=I=-14:TP=-1.5:LRA=11`).

### C. Cuplikan `narasi.srt` (24 blok subtitle)
```srt
1
00:00:00,000 --> 00:00:03,440
Before the humming mainframes of the Apollo program ever lit up a

2
00:00:03,440 --> 00:00:06,600
console, the arithmetic of the cosmos was solved by hand.

3
00:00:07,160 --> 00:00:10,220
In the drafty rooms of Langley and the annexes of Cape Kennedy,
```

### D. Log Eksekusi & Uji Idempotensi (Exit Code `0`)
```text
09:10:48 [INFO] Using LLM provider: gemini
09:10:52 [INFO] Saved outline.json (2 chapters).
09:10:56 [INFO] Saved narasi.txt (254 words).
09:11:57 [INFO] Concatenating 7 audio segments...
09:11:59 [INFO] Saved normalized vo.wav at D:\Project\videogen\episodes\ep00_smoke_test\vo.wav
09:14:38 [INFO] Saved narasi.srt (24 subtitle blocks from 255 words, audio=101.97s).
```
Uji idempotensi (dijalankan ulang tanpa `--force`):
```text
09:14:46 [INFO] Idempotent skip: outline.json and narasi.txt already exist and are valid.
09:14:47 [INFO] Idempotent skip: vo.wav already exists and is non-empty.
09:14:51 [INFO] Idempotent skip: narasi.srt already exists and is non-empty.
```

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
1. **Model Default Gemini (`gemini-2.5-flash` 404):** API Gemini mengembalikan `404 NOT_FOUND` untuk `gemini-2.5-flash` pada akun baru dan menyarankan `gemini-3.5-flash-lite`.
   - **Solusi:** Memperbarui default `GEMINI_MODEL` di `src/llm_client.py` dan `.env.example` menjadi `gemini-3.5-flash-lite`.
2. **Konflik PyAV (`av==19.0.2`) dengan `faster-whisper==1.2.1`:** `faster_whisper.audio.decode_audio` memanggil `av.open(..., metadata_errors="ignore")` yang sudah dihapus pada PyAV 19.
   - **Solusi:** Menambahkan fungsi `load_audio_16k_mono()` di `scripts/00c_generate_srt.py` menggunakan FFmpeg pipe (`16kHz mono float32`) sehingga `model.transcribe()` menerima `np.ndarray` langsung tanpa bergantung pada `av.open()`.

---

## 5. Panduan Verifikasi Manual di PowerShell
```powershell
.\.venv\Scripts\Activate.ps1

# Jalankan ulang paksa (opsional) atau uji idempotensi
python scripts/00a_generate_script.py --episode episodes/ep00_smoke_test
python scripts/00b_generate_vo.py --episode episodes/ep00_smoke_test
python scripts/00c_generate_srt.py --episode episodes/ep00_smoke_test

# Cek durasi vo.wav dan jumlah blok narasi.srt
ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 episodes/ep00_smoke_test/vo.wav
Get-Content episodes/ep00_smoke_test/narasi.srt | Select-Object -First 15
```
