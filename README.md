# Videogen Documentary Studio Workbench (Zero-Subscription)

An automated documentary video production pipeline built with Python, OpenCLIP, `faster-whisper`, `edge-tts` / Gemini TTS, FFmpeg, and a Remotion Motion Diagram Engine, wrapped in a local **Studio Workbench** (Flask/Waitress Web UI + Unified CLI + Multi-Gemini Key Pool). Supports both **YouTube Main (Landscape 16:9 `1920x1080`)** and **YouTube Shorts (Portrait 9:16 `1080x1920`)**.

---

## 1. Key Features

- **Multi-Gemini Key Pool (`studio/gemini_pool.py`):** Named API keys stored locally in `data/gemini_keys.json` (always masked in UI/HTTP responses), with Priority Failover / Round-Robin rotation, automatic 60s cooldown on `429`/`5xx`/timeouts, model fallback, and live health checks.
- **Fact-Grounded Scriptwriting (`00a_generate_script.py` & `src/fact_grounder.py`):** Optional Wikipedia fact-grounding (`facts.json`), custom system prompts, AI cliché filtering, and adaptive structure for multi-chapter long-form documentaries or tight 1-chapter YouTube Shorts.
- **Dual-Provider Voiceover & Subtitles (`00b_generate_vo.py`, `00c_generate_srt.py`):** Supports `edge-tts` and Gemini TTS (`single` or 2-speaker `dialogue` mode with 30 prebuilt voices), `-14 LUFS` loudness normalization, automatic chapter pauses, and `faster-whisper` SRT generation.
- **Public Domain & Stock Asset Pipeline (`01a_fetch_assets.py`, `01b_filter_assets.py`):** Fetchers for Wikimedia Commons (images & video), NASA Image & Video Library, Internet Archive (`prelinger`), Pixabay, and Pexels, with automated resolution, aspect, black-frame, and scan-border filtering.
- **Semantic Visual Matcher & Vision QC (`02_visual_matcher.py`, `src/vision_qc.py`):** OpenCLIP (`ViT-B-32`) matching with local embedding cache (`vault/clip_cache.npz`), 5-episode Anti-Repeat, companion Shorts reuse, Halal / Objects-Only visual guardrails, and Gemini Vision `3x2` grid Auto-QC with auto-swap.
- **Remotion Motion Diagrams (`remotion/`, `src/diagram_planner.py`, `src/remotion_renderer.py`):** Optional data-driven animated diagrams (`ScaleComparison`, `MetricCounter`, `TimelineStep`, `ProcessFlow`, and custom `LayeredSvgAnimator`) with still-frame Vision QC.
- **1080p/Portrait Compositor & Assembler (`03_compose_beats.py`, `04_assemble_video.py`):** Pillow-rendered overlays (Archive Source Badges, Chapter Lower Thirds / Clean Title Cards, Stat Callouts, End Credits), Ken Burns / smart-crop pan motion, color grading presets, optional burn-in ASS subtitles, non-music ambient/SFX mode, and RAM-safe parallel rendering.

---

## 2. Setup & Configuration

1. **Python Virtual Environment & Dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **FFmpeg:** Ensure `ffmpeg` and `ffprobe` are installed and available on your system `PATH`.
3. **Environment Variables:** Copy `.env.example` to `.env` and configure `LLM_PROVIDER`, optional `GEMINI_API_KEY`, `PIXABAY_API_KEY`, `PEXELS_API_KEY`, or `OLLAMA_MODEL`. Additional Gemini keys can be added securely in the Web UI under **Settings & API Keys** (`data/gemini_keys.json`).
4. **Optional Remotion Motion Diagrams:**
   ```powershell
   cd remotion
   npm install
   cd ..
   ```

---

## 3. Running the Studio Web UI (`run.bat`)

Double-click **`run.bat`** or run from PowerShell:
```powershell
.\run.bat
```
The Waitress server starts on `http://127.0.0.1:8766/` and opens the browser with 6 tabs:

1. **Settings & API Keys:** Manage named Gemini API keys (`data/gemini_keys.json`, always masked), Priority Failover / Round-Robin modes, 60s cooldown (`429/5xx`), model fallback, and live key health tests.
2. **Trend Research:** Hybrid niche discovery (public YouTube/Google autocomplete + 1–3 month historical/seasonal calendar + Gemini CTR & public-domain archive availability scoring) + **1-Click Send to Brief Studio**.
3. **Brief Studio:** Built-in and custom style presets, Reference Transcript Style Analyzer, **Upload Target** (`youtube_main` vs `youtube_shorts`) & **Canvas** (`landscape` vs `portrait`) selector, `edge-tts` voice preview, `brief.json` generator, and thumbnail prompt generator.
4. **Workflow:** 6-stage orchestration with Checkpoint pauses (`00a` inline `narasi.txt` editor, `02` storyboard review), real-time logs in the **Background Job Drawer**, and `vo.wav` / `final_output.mp4` preview players.
5. **Storyboard & Assets:** Review all `visual_plan.json` beats, swap assets from `vault/media/`, change `motion_effect`, inspect Vision QC badges (`PASS` / `AUTO-SWAPPED` / `FLAGGED`), and upload `.ttf`/`.otf` fonts to `assets/fonts/` or audio tracks to `assets/bgm/` / `assets/ambient/`.
6. **YouTube Packaging:** Generates CTR title variations, SEO description with **Auto-Chapter Timestamps** and **Public Domain Attribution**, validated YouTube tags (`<= 500` chars), pinned comment ideas, and a **Monetization & Compliance Checklist**.

---

## 4. Unified CLI (`cli.py`)

All Studio modules can also be invoked directly from the CLI:
```powershell
# 1. Start the Web UI
.\.venv\Scripts\python.exe cli.py serve --port 8766 --open

# 2. Topic Research & Niche Checker
.\.venv\Scripts\python.exe cli.py trend --seed "Apollo 11" --lang en --target both
.\.venv\Scripts\python.exe cli.py trend --check "Cold War submarines" --lang en

# 3. Create Brief & Thumbnail Prompts
.\.venv\Scripts\python.exe cli.py brief --topic "The 1202 Alarm of Apollo 11" --target youtube_shorts --canvas portrait --preset shorts_micro_history --create-episode

# 4. Run Pipeline (supports --start-from, --stop-after, --force, --clean-work)
.\.venv\Scripts\python.exe cli.py run --episode episodes/ep02_shorts_test --start-from 00b

# 5. Generate YouTube Upload Package
.\.venv\Scripts\python.exe cli.py package --episode episodes/ep02_shorts_test
```

---

## 5. Headless PowerShell Mode (`run_episode.ps1`)

For daily batch production without opening the Web UI:
```powershell
.\run_episode.ps1 -EpisodeDir episodes/ep01_produksi
.\run_episode.ps1 -EpisodeDir episodes/ep01_produksi -StartFrom 02 -Force
.\run_episode.ps1 -EpisodeDir episodes/ep01_produksi -CleanWork
```

---

## 6. Production-to-Upload Workflow

### A. Routine Episode Production (`ep02`+)
1. **Generate Script, VO, SRT, Assets, & Storyboard (`00a` -> `02`):**
   ```powershell
   .\.venv\Scripts\python.exe cli.py run --episode episodes/<episode_id> --stop-after 02
   ```
   This runs script generation (`00a`), VO synthesis + chapter pauses + `work/chapter_timestamps.json` (`00b`), Whisper SRT (`00c`), asset fetching & filtering (`01a`–`01b`), and OpenCLIP matching + `3x2` Vision QC (`02`).
2. **Quick Storyboard Review:**
   - Open the Web UI (`run.bat`) -> **Storyboard & Assets** tab.
   - Inspect any `flagged` beats, swap assets manually via the dropdown if needed, and save changes.
   - Verify chapter transition points in `visual_plan.json` align cleanly with chapter openings.
3. **Final Render (`03` -> `04`):**
   ```powershell
   .\.venv\Scripts\python.exe cli.py run --episode episodes/<episode_id> --start-from 03
   ```
   *(If you only swap 1–2 beats manually after rendering, delete only the affected `work/beat_XXX.mp4` files, run `03_compose_beats.py` without `--force`, and then run `04_assemble_video.py --force`.)*
4. **Generate Packaging:**
   - Open the **YouTube Packaging** tab -> click **Generate Upload Package** (or run `cli.py package --episode episodes/<episode_id>`).
   - Verify duration, chapter timestamps, tags (`<= 500` chars), and `CC BY-SA` / Public Domain attribution match the final render.

### B. YouTube Studio Upload & Compliance Checklist
1. **Upload Video & Metadata (`final_output.mp4`):**
   - Upload `final_output.mp4` initially as **Unlisted**.
   - Paste the **Title**, **SEO Description + Chapters + Archival Credits**, and **Tags** from `youtube_package.json` / `youtube_package.md`.
   - Upload a custom **Thumbnail** (for `youtube_main`, verify text and silhouettes stay legible at ~150px mobile preview size).
2. **Compliance & Video Elements:**
   - **Category:** `Science & Technology` or `Education`.
   - **Video & Metadata Language:** `English (United States)`.
   - **Altered or synthetic content:** Select **Yes** when using AI voiceover.
   - **Subtitles:** Upload `narasi.srt` as **English (United States)** for accurate captions and indexing.
   - **End Screen (Main):** Place *Subscribe* / *Best for viewer* cards in the final 20 seconds without covering overlays.
3. **Final Verification & Publish:**
   - Wait for 1080p HD processing and Copyright **Checks** to turn green while **Unlisted**, then switch to **Public** or **Schedule**, and post the **Pinned Comment** immediately after publishing.

---

## 7. Running Tests

> **Test Isolation Rule:** All unit tests in `tests/` MUST read sample data from `tests/fixtures/` or create isolated `tempfile.TemporaryDirectory()` workspaces — NEVER read directly from `episodes/<ep_id>/`, so old production episode folders can be archived or deleted freely.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
