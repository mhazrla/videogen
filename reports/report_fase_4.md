# Laporan Penyelesaian Fase 4: Renderer Klip 1080p & Perakitan Video Final

- **Status:** SELESAI (Lulus Uji Mandiri)
- **Tanggal Penyelesaian:** 2026-12-11

---

## 1. Checklist Tugas
- [x] **T4.1 — Generator Overlay PNG (`src/overlay_builder.py`):** Merender PNG transparan `1920x1080` via Pillow (bebas bug `drawtext` Windows) dengan fallback otomatis ke font sistem Windows (`georgia.ttf`, `segoeui.ttf`, `consola.ttf`) jika `assets/fonts/` kosong:
  - Archive Source Badge (pojok kanan atas, semi-transparan).
  - Chapter Lower Third (pojok kiri bawah, 4 detik pertama saat `is_chapter_start == true`).
  - End Credits (daftar atribusi unik dari `.meta.json`).
- [x] **T4.2 — Beat Composer (`scripts/03_compose_beats.py`):**
  - Merender 18 beats ke `work/beat_001.mp4` .. `work/beat_018.mp4` (`1920x1080`, `30fps`, `libx264`, `yuv420p`, tanpa audio) dengan *cumulative frame accounting* agar 0 audio drift.
  - Foto: latar belakang *blurred & darkened* untuk rasio non-16:9, vignette halus, serta Ken Burns sub-pixel (`cv2.warpAffine` `INTER_LINEAR`) sesuai `motion_effect` bebas jitter.
  - Video: pemotongan dari `clip_start_sec` dengan pengaman *clamp* & `-stream_loop -1` jika durasi sumber lebih pendek.
  - Auto-resume per klip & batas paralelisme `max_workers=2`.
- [x] **T4.3 — Final Assembler (`scripts/04_assemble_video.py`):**
  - Merender `work/end_credits.mp4` (7 detik, 14 sumber unik).
  - Menggabungkan 19 klip via FFmpeg `concat` demuxer (`-c copy`) -> `work/video_only.mp4`.
  - Menggabungkan `vo.wav` (dengan fallback warning yang aman saat `assets/bgm/` kosong) -> `episodes/ep00_smoke_test/final_output.mp4`.
  - Memperbarui `vault/usage_history.json` tanpa duplikasi entri episode.

---

## 2. Daftar File yang Dibuat / Dimodifikasi
| File | Fungsi |
| :--- | :--- |
| `src/overlay_builder.py` | Generator PNG transparan `1920x1080` (Archive Badge, Lower Third, End Credits) via Pillow |
| `scripts/03_compose_beats.py` | Renderer 18 klip beat `1080p 30fps` (Ken Burns `cv2.warpAffine`, video clamp, auto-resume) |
| `scripts/04_assemble_video.py` | Assembler `final_output.mp4` via FFmpeg `concat` demuxer (`-c copy`) + VO/BGM + `usage_history.json` |
| `vault/usage_history.json` | Riwayat pemakaian 14 aset unik pada `ep00_smoke_test` |
| `reports/report_fase_4.md` | Laporan hasil penyelesaian dan pengujian Fase 4 |

---

## 3. Bukti Pengujian (`ffprobe`, Waktu Render, & `usage_history.json`)

### A. Output `ffprobe` pada `episodes/ep00_smoke_test/final_output.mp4`
```json
{
    "streams": [
        {
            "codec_name": "h264",
            "codec_type": "video",
            "width": 1920,
            "height": 1080,
            "pix_fmt": "yuv420p",
            "r_frame_rate": "30/1"
        },
        {
            "codec_name": "aac",
            "codec_type": "audio",
            "sample_rate": "48000",
            "channels": 2,
            "r_frame_rate": "0/0"
        }
    ],
    "format": {
        "duration": "108.964714",
        "size": "47065184",
        "bit_rate": "3455444"
    }
}
```
*(Durasi `108.96s` = `vo.wav` `101.97s` + `End Credits` `7.00s`; sinkron penuh tanpa drift).*

### B. Waktu Render & Uji Idempotensi (Exit Code `0`)
- **`03_compose_beats.py` (18 beats, `max_workers=2`):** `204.41s` (~3m 24s)
- **`04_assemble_video.py` (`concat -c copy` + mux):** `5.72s`
- **Uji Idempotensi (tanpa `--force`):**
  ```text
  10:11:32 [INFO] Idempotent skip: all 18 beat clips already rendered and valid.
  10:11:33 [INFO] Idempotent skip: final_output.mp4 already exists and is valid.
  ```

### C. Cuplikan `vault/usage_history.json`
```json
{
  "episodes": [
    "ep00_smoke_test"
  ],
  "asset_usage": {
    "wikimedia_50107768.jpg": [
      "ep00_smoke_test"
    ],
    "archive_0649_Television_Commercials_Color_Camera_Only_20_01_02_00.mp4": [
      "ep00_smoke_test"
    ]
  }
}
```
*(Total 14 aset unik tercatat untuk `ep00_smoke_test`).*

---

## 4. Kendala / Bug yang Ditemukan & Solusinya
- **Folder `assets/bgm/` dan `assets/fonts/` masih kosong:** Sesuai skenario smoke test awal, belum ada file musik latar atau font kustom di `assets/`.
  - **Solusi:** `src/overlay_builder.py` otomatis menggunakan font sistem Windows (`georgia.ttf`, `segoeui.ttf`, `consola.ttf`), dan `scripts/04_assemble_video.py` mencatat `[WARNING]` lalu melanjutkan perakitan dengan `vo.wav` saja tanpa crash.

---

## 5. Panduan Putar Video & Verifikasi Manual di PowerShell
```powershell
# Putar video final di pemutar media default Windows
Start-Process episodes/ep00_smoke_test/final_output.mp4

# Verifikasi idempotensi dari PowerShell
.\.venv\Scripts\Activate.ps1
python scripts/03_compose_beats.py --episode episodes/ep00_smoke_test
python scripts/04_assemble_video.py --episode episodes/ep00_smoke_test
```
