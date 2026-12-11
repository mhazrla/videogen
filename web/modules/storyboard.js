import { apiFetch } from "/app.js";

const MOTION_OPTIONS = ["ken_burns_in", "ken_burns_out", "pan_left", "pan_right", "static_clip"];

export async function renderStoryboardTab(container) {
  const [epRes, assetsRes] = await Promise.all([
    apiFetch("/api/briefs/episodes"),
    apiFetch("/api/assets"),
  ]);
  const episodes = epRes.episodes || [];
  if (!episodes.length) {
    container.innerHTML = `<div class="card"><h3>Storyboard &amp; Assets</h3><p class="muted">Belum ada episode.</p></div>`;
    return;
  }

  const savedEp = localStorage.getItem("videogen_selected_ep");
  const selectedId = episodes.some((e) => e.episode_id === savedEp)
    ? savedEp
    : episodes[0].episode_id;

  const sb = await apiFetch(`/api/storyboard/${selectedId}`);
  const plan = sb.visual_plan;
  const vaultAssets = sb.vault_assets || [];

  container.innerHTML = `
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;">
        <div>
          <h3 style="margin:0;">Checkpoint 2: Storyboard Workbench</h3>
          <span class="muted">${sb.brief.title} · <code>${sb.brief.upload_target}</code> · <code>${sb.brief.canvas_format}</code></span>
        </div>
        <div style="display:flex; gap:8px; align-items:center;">
          <select id="sb-ep-select" style="width:auto;">
            ${episodes.map((e) => `<option value="${e.episode_id}" ${e.episode_id === selectedId ? "selected" : ""}>${e.episode_id}</option>`).join("")}
          </select>
          <button id="sb-render-btn" class="btn btn-primary btn-sm" type="button">Render 03 → 04</button>
        </div>
      </div>
      <div id="sb-msg" class="muted" style="margin-top:8px;"></div>
    </div>

    ${
      plan && plan.beats
        ? `<div class="card">
            <h3>Visual Beats (${plan.beats.length} beats · ${plan.total_duration_sec}s)</h3>
            <table>
              <thead>
                <tr><th>Beat</th><th>Preview</th><th>Narasi</th><th>Aset &amp; Motion (Swap)</th></tr>
              </thead>
              <tbody>
                ${plan.beats
                  .map(
                    (b) => `
                  <tr>
                    <td><b>#${b.beat_index}</b><br>${b.start_sec}s–${b.end_sec}s<br><small>Score: ${b.similarity_score}</small></td>
                    <td>
                      <img src="/api/media/episode/${selectedId}/work/thumbs/beat_${String(b.beat_index).padStart(3, "0")}.jpg" width="160" style="border-radius:4px;" onerror="this.style.display='none'">
                      <br><span class="badge badge-muted">${b.media_type}</span>
                    </td>
                    <td>${b.narration_text}<br><small class="muted">${b.source_badge_text || ""}</small></td>
                    <td style="min-width:240px;">
                      <select class="sb-asset-sel" data-beat="${b.beat_index}" style="margin-bottom:6px;">
                        ${vaultAssets
                          .map(
                            (va) =>
                              `<option value="${va.filename}" ${va.filename === b.asset_filename ? "selected" : ""}>${va.filename} (${va.media_type}${va.recently_used ? " · recent" : ""})</option>`
                          )
                          .join("")}
                      </select>
                      <select class="sb-motion-sel" data-beat="${b.beat_index}" style="margin-bottom:6px;">
                        ${MOTION_OPTIONS.map((m) => `<option value="${m}" ${m === b.motion_effect ? "selected" : ""}>${m}</option>`).join("")}
                      </select>
                      <button class="btn btn-sm sb-swap-btn" data-beat="${b.beat_index}" type="button">Simpan Beat</button>
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>`
        : `<div class="card"><p class="muted"><code>visual_plan.json</code> belum tersedia. Jalankan tahap <code>02</code> di tab Workflow terlebih dahulu.</p></div>`
    }

    <div class="grid-2">
      <div class="card">
        <h3>Manajemen Font (<code>assets/fonts/</code>)</h3>
        <p class="muted">Terpasang: ${(assetsRes.fonts || []).map((f) => f.name).join(", ") || "Kosong (memakai font sistem Windows)"}</p>
        <form id="upload-font-form" style="display:flex; gap:8px; align-items:center;">
          <input type="file" id="font-file" accept=".ttf,.otf" required>
          <button class="btn btn-sm" type="submit">Upload Font</button>
        </form>
      </div>
      <div class="card">
        <h3>Manajemen Musik Latar (<code>assets/bgm/</code>)</h3>
        <p class="muted">Terpasang: ${(assetsRes.bgm || []).map((f) => f.name).join(", ") || "Kosong (VO only)"}</p>
        <form id="upload-bgm-form" style="display:flex; gap:8px; align-items:center;">
          <input type="file" id="bgm-file" accept=".mp3,.wav,.ogg,.m4a,.flac" required>
          <button class="btn btn-sm" type="submit">Upload BGM</button>
        </form>
      </div>
    </div>
  `;

  document.getElementById("sb-ep-select").addEventListener("change", (e) => {
    localStorage.setItem("videogen_selected_ep", e.target.value);
    renderStoryboardTab(container);
  });

  document.getElementById("sb-render-btn").addEventListener("click", async () => {
    const res = await apiFetch(`/api/workflow/${selectedId}/run`, {
      method: "POST",
      body: JSON.stringify({ start_from: "03", force: true }),
    });
    document.getElementById("sb-msg").textContent = `Render job ${res.job.id} dimulai (lihat Background Jobs).`;
  });

  container.querySelectorAll(".sb-swap-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const beatIdx = Number(btn.dataset.beat);
      const asset = container.querySelector(`.sb-asset-sel[data-beat="${beatIdx}"]`).value;
      const motion = container.querySelector(`.sb-motion-sel[data-beat="${beatIdx}"]`).value;
      await apiFetch(`/api/storyboard/${selectedId}/swap`, {
        method: "POST",
        body: JSON.stringify({ beat_index: beatIdx, asset_filename: asset, motion_effect: motion }),
      });
      document.getElementById("sb-msg").textContent = `Beat #${beatIdx} diperbarui ke ${asset} (${motion}).`;
    });
  });

  async function handleUpload(formId, inputId, category) {
    document.getElementById(formId).addEventListener("submit", async (e) => {
      e.preventDefault();
      const file = document.getElementById(inputId).files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append("category", category);
      fd.append("file", file);
      await fetch("/api/assets/upload", { method: "POST", body: fd });
      await renderStoryboardTab(container);
    });
  }
  handleUpload("upload-font-form", "font-file", "fonts");
  handleUpload("upload-bgm-form", "bgm-file", "bgm");
}
