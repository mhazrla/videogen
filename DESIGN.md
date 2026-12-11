# Videogen Documentary Studio Workbench — Design System (`DESIGN.md`)

Spesifikasi desain antarmuka lokal berbasis **Vanilla HTML/CSS/JS** tanpa *build step*, mematuhi standar aksesibilitas **WCAG AA** untuk mode **Dark** (default) dan **Light**.

---

## 1. Prinsip Desain
- **Editorial Precision:** Nuansa *darkroom / editing suite* yang tenang, minim distraksi visual, dengan aksen *amber/gold* dokumenter (`#D6AA52` / `#B58428`) untuk penanda status aktif dan CTA utama.
- **Kontras WCAG AA:** Rasio kontras teks utama minimal `>= 7:1` pada latar kartu (`#161A22` di Dark, `#FFFFFF` di Light), dan teks sekunder minimal `>= 4.5:1`.
- **Zero-Build & Fast:** Seluruh token warna, spasi, dan tipografi didefinisikan di `web/tokens.css`.

---

## 2. Semantic Color Tokens (`web/tokens.css`)
| Token | Dark Mode | Light Mode | Fungsi |
| :--- | :--- | :--- | :--- |
| `--bg-app` | `#0E1117` | `#F4F5F7` | Latar kanvas utama |
| `--bg-surface` | `#161B24` | `#FFFFFF` | Panel, kartu, dan modal |
| `--bg-elevated` | `#1E2532` | `#EBEEF3` | Header tabel, input, drawer |
| `--text-primary` | `#F0F4F8` | `#111827` | Judul dan isi utama |
| `--text-secondary` | `#9AA5B4` | `#4B5563` | Label, metadata, timestamp |
| `--accent` | `#D6AA52` | `#A6751A` | Tombol utama, tab aktif |
| `--accent-text` | `#11141B` | `#FFFFFF` | Teks di atas `--accent` |
| `--border` | `#2A3241` | `#D1D5DB` | Garis pemisah 1px |
| `--status-ok` | `#2EA043` | `#15803D` | Healthy / Completed |
| `--status-warn` | `#D29922` | `#B45309` | Cooldown / Warning |
| `--status-err` | `#F85149` | `#B91C1C` | Invalid / Failed |

---

## 3. Struktur Layout SPA
1. **Top Bar (`56px`):** Brand title, status ringkas Gemini Key Pool, dan tombol toggle **Dark / Light**.
2. **Tab Navigation:** `Workflow` · `Trend Research` · `Brief Studio` · `Storyboard & Assets` · `YouTube Packaging` · `Settings & API Keys`.
3. **Main Workspace:** Kontainer responsif (`max-width: 1320px`) dengan kartu 2-kolom dan formulir terstruktur.
4. **Persistent Background Job Drawer:** Bilah tetap di bagian bawah layar menampilkan jumlah job aktif, status terakhir, tombol *Expand/Collapse*, daftar job, *progress bar*, dan *live log console*.
