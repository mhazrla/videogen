import { apiFetch } from "/app.js";

const MOTION_OPTIONS = [
  "zoom_in",
  "zoom_out",
  "pan_left",
  "pan_right",
  "static_hold",
  "ken_burns_in",
  "ken_burns_out",
  "static_clip",
];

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
  const gr = sb.guardrail_report;
  const guardrailActive = sb.brief.visual_guardrail_mode && sb.brief.visual_guardrail_mode !== "off";
  const hideBlocked = localStorage.getItem("videogen_hide_blocked") !== "false" && guardrailActive;

  const visibleVaultAssets = hideBlocked
    ? vaultAssets.filter((va) => !va.guardrail_blocked)
    : vaultAssets;

  container.innerHTML = `
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;">
        <div>
          <h3 style="margin:0;">Checkpoint 2: Storyboard Workbench</h3>
          <span class="muted">${sb.brief.title} · <code>${sb.brief.upload_target}</code> · <code>${sb.brief.canvas_format}</code></span>
        </div>
        <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
          <label style="display:inline-flex; gap:6px; align-items:center; font-size:13px;">
            <input id="sb-hide-blocked" type="checkbox" style="width:auto;" ${hideBlocked ? "checked" : ""}> Sembunyikan Aset Terblokir Guardrail
          </label>
          <select id="sb-ep-select" style="width:auto;">
            ${episodes.map((e) => `<option value="${e.episode_id}" ${e.episode_id === selectedId ? "selected" : ""}>${e.episode_id}</option>`).join("")}
          </select>
          <button id="sb-render-btn" class="btn btn-primary btn-sm" type="button">Render 03 → 04</button>
        </div>
      </div>
      ${
        gr
          ? `<div style="margin-top:8px; font-size:13px;">
               <span class="badge badge-ok">Guardrail: ${gr.mode} (${gr.sensitivity})</span>
               <span class="muted" style="margin-left:8px;">${gr.passed_assets} lolos · ${gr.blocked_assets} diblokir</span>
             </div>`
          : ""
      }
      ${
        sb.vision_qc_report
          ? `<div style="margin-top:6px; font-size:13px;">
               <span class="badge badge-ok">Vision QC: ${sb.vision_qc_report.checked || 0} checked</span>
               <span class="muted" style="margin-left:8px;">${sb.vision_qc_report.flagged || 0} flagged · ${sb.vision_qc_report.auto_swapped || 0} auto-swapped</span>
             </div>`
          : ""
      }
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
                  .map((b) => {
                    const activeMotion = String(b.camera_motion || b.motion_effect || "zoom_in").toLowerCase();
                    const thumbSrc = b.thumb_url || (b.media_type === "image" ? `/api/media/vault/${encodeURIComponent(b.asset_filename)}` : "");
                    const isDiagram = b.asset_type === "motion_diagram" || b.media_type === "motion_diagram";
                    const diagTemplate = (b.diagram_spec && b.diagram_spec.template) || "";
                    const diagTitle = (b.diagram_spec && b.diagram_spec.data && (b.diagram_spec.data.title || b.diagram_spec.data.label)) || "";
                    const hasCurrentInList = visibleVaultAssets.some((va) => va.filename === b.asset_filename);
                    const assetOptions = hasCurrentInList
                      ? visibleVaultAssets
                      : [{ filename: b.asset_filename, media_type: b.media_type, recently_used: false, guardrail_blocked: false }, ...visibleVaultAssets];
                    return `
                  <tr>
                    <td><b>#${b.beat_index}</b><br>${b.start_sec}s–${b.end_sec}s<br><small>Score: ${b.similarity_score}</small></td>
                    <td>
                      <img src="${thumbSrc}" width="160" style="border-radius:4px;" onerror="this.style.display='none'">
                      <br>${
                        isDiagram
                          ? `<span class="badge badge-ok">DIAGRAM: ${diagTemplate}</span>${diagTitle ? `<br><small class="muted">${diagTitle}</small>` : ""}`
                          : `<span class="badge badge-muted">${b.media_type}</span>`
                      }
                      <span class="badge badge-muted">${activeMotion}</span>
                      ${
                        b.vision_qc_status === "auto_swapped"
                          ? `<br><span class="badge badge-ok" title="${(b.vision_qc_note || "").replace(/"/g, "&quot;")}">QC: AUTO-SWAPPED</span>`
                          : b.vision_qc_status === "flagged"
                            ? `<br><span class="badge badge-warn" title="${(b.vision_qc_note || "").replace(/"/g, "&quot;")}">QC: FLAGGED</span>`
                            : b.vision_qc_status === "pass"
                              ? `<br><span class="badge badge-muted">QC: PASS</span>`
                              : ""
                      }
                      ${b.stat_callout ? `<br><span class="badge badge-ok">STAT: ${b.stat_callout.value}</span>` : ""}
                    </td>
                    <td>${b.narration_text}<br><small class="muted">${b.source_badge_text || ""}</small></td>
                    <td style="min-width:240px;">
                      <select class="sb-asset-sel" data-beat="${b.beat_index}" style="margin-bottom:6px;">
                        ${assetOptions
                          .map(
                            (va) =>
                              `<option value="${va.filename}" ${va.filename === b.asset_filename ? "selected" : ""}>${va.filename} (${va.media_type}${va.recently_used ? " · recent" : ""}${va.guardrail_blocked ? " · [BLOCKED]" : ""})</option>`
                          )
                          .join("")}
                      </select>
                      <select class="sb-motion-sel" data-beat="${b.beat_index}" style="margin-bottom:6px;">
                        ${MOTION_OPTIONS.map((m) => `<option value="${m}" ${m.toLowerCase() === activeMotion ? "selected" : ""}>${m}</option>`).join("")}
                      </select>
                      <button class="btn btn-sm sb-swap-btn" data-beat="${b.beat_index}" type="button">Simpan Beat</button>
                      ${
                        isDiagram && b.fallback_asset
                          ? `<button class="btn btn-sm sb-revert-btn" data-beat="${b.beat_index}" data-fallback="${b.fallback_asset}" type="button" style="margin-left:4px;">Revert Fallback</button>`
                          : ""
                      }
                    </td>
                  </tr>`;
                  })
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
      <div class="card">
        <h3>Ambient SFX Non-Musik (<code>assets/ambient/</code>)</h3>
        <p class="muted">Terpasang: ${(assetsRes.ambient || []).map((f) => f.name).join(", ") || "Kosong"}</p>
        <form id="upload-ambient-form" style="display:flex; gap:8px; align-items:center;">
          <input type="file" id="ambient-file" accept=".mp3,.wav,.ogg,.m4a,.flac" required>
          <button class="btn btn-sm" type="submit">Upload Ambient</button>
        </form>
      </div>
      <div class="card">
        <h3>SFX Foley Non-Musik (<code>assets/sfx/</code>)</h3>
        <p class="muted">Terpasang: ${(assetsRes.sfx || []).map((f) => f.name).join(", ") || "Kosong (otomatis dibuat starter foley)"}</p>
        <form id="upload-sfx-form" style="display:flex; gap:8px; align-items:center;">
          <input type="file" id="sfx-file" accept=".mp3,.wav,.ogg,.m4a,.flac" required>
          <button class="btn btn-sm" type="submit">Upload SFX</button>
        </form>
      </div>
    </div>
  `;

  document.getElementById("sb-hide-blocked").addEventListener("change", (e) => {
    localStorage.setItem("videogen_hide_blocked", e.target.checked ? "true" : "false");
    renderStoryboardTab(container);
  });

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
      const res = await apiFetch(`/api/storyboard/${selectedId}/swap`, {
        method: "POST",
        body: JSON.stringify({ beat_index: beatIdx, asset_filename: asset, motion_effect: motion }),
      });
      document.getElementById("sb-msg").textContent = `Beat #${beatIdx} diperbarui ke ${asset} (${motion}).`;
      if (res && res.beat && res.beat.thumb_url) {
        const rowImg = btn.closest("tr")?.querySelector("img");
        if (rowImg) {
          rowImg.style.display = "";
          rowImg.src = res.beat.thumb_url;
        }
      }
    });
  });

  container.querySelectorAll(".sb-revert-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const beatIdx = Number(btn.dataset.beat);
      const fallbackAsset = btn.dataset.fallback;
      if (!fallbackAsset) return;
      await apiFetch(`/api/storyboard/${selectedId}/swap`, {
        method: "POST",
        body: JSON.stringify({ beat_index: beatIdx, asset_filename: fallbackAsset }),
      });
      document.getElementById("sb-msg").textContent = `Beat #${beatIdx} dikembalikan ke fallback ${fallbackAsset}.`;
      await renderStoryboardTab(container);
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
  handleUpload("upload-ambient-form", "ambient-file", "ambient");
  handleUpload("upload-sfx-form", "sfx-file", "sfx");
}
