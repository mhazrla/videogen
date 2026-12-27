import { apiFetch } from "/app.js";

export async function renderWorkflowTab(container) {
  const epRes = await apiFetch("/api/briefs/episodes");
  const episodes = epRes.episodes || [];
  if (!episodes.length) {
    container.innerHTML = `<div class="card"><h3>Workflow Pipeline</h3><p class="muted">Belum ada episode di folder <code>episodes/</code>. Buat episode baru di tab Brief Studio.</p></div>`;
    return;
  }

  const savedEp = localStorage.getItem("videogen_selected_ep");
  const selectedId = episodes.some((e) => e.episode_id === savedEp)
    ? savedEp
    : episodes[0].episode_id;

  const [wf, scriptData] = await Promise.all([
    apiFetch(`/api/workflow/${selectedId}`),
    apiFetch(`/api/storyboard/${selectedId}/script`),
  ]);

  container.innerHTML = `
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;">
        <div>
          <h3 style="margin:0;">6-Stage Production Workflow</h3>
          <span class="muted">Target: <code>${wf.brief.upload_target}</code> · Kanvas: <code>${wf.brief.canvas_format}</code></span>
        </div>
        <div style="display:flex; gap:8px; align-items:center;">
          <label for="wf-ep-select" style="font-size:13px; color:var(--text-secondary);">Episode:</label>
          <select id="wf-ep-select" style="width:auto;">
            ${episodes.map((e) => `<option value="${e.episode_id}" ${e.episode_id === selectedId ? "selected" : ""}>${e.episode_id} — ${e.title}</option>`).join("")}
          </select>
        </div>
      </div>

      <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px; margin:16px 0;">
        ${(wf.stages || [])
          .map(
            (s) => `
          <div style="background:var(--bg-elevated); padding:10px; border-radius:6px; border:1px solid var(--border);">
            <div style="font-size:12px; color:var(--text-secondary);">Stage ${s.id}</div>
            <div style="font-weight:600; margin:4px 0;">${s.name}</div>
            <span class="badge ${s.ready ? "badge-ok" : "badge-muted"}">${s.ready ? "Ready" : "Pending"}</span>
          </div>`
          )
          .join("")}
      </div>

      <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-top:12px;">
        <select id="wf-start-from" style="width:auto;">
          <option value="00a">Start From: 00a (Script)</option>
          <option value="00b">Start From: 00b (VO)</option>
          <option value="00c">Start From: 00c (SRT)</option>
          <option value="01a">Start From: 01a (Fetch)</option>
          <option value="01b">Start From: 01b (Filter)</option>
          <option value="02">Start From: 02 (Matcher)</option>
          <option value="03">Start From: 03 (Compose)</option>
          <option value="04">Start From: 04 (Assemble)</option>
        </select>
        <label style="display:inline-flex; gap:6px; align-items:center; font-size:13px;">
          <input id="wf-force" type="checkbox" style="width:auto;"> Force
        </label>
        <label style="display:inline-flex; gap:6px; align-items:center; font-size:13px;">
          <input id="wf-clean" type="checkbox" style="width:auto;"> CleanWork
        </label>
        ${
          wf.brief.upload_target === "youtube_main"
            ? `<label style="display:inline-flex; gap:6px; align-items:center; font-size:13px;">
                <input id="wf-include-companions" type="checkbox" style="width:auto;"> Include Companions
              </label>`
            : ""
        }
        <button id="wf-run-cp1" class="btn btn-sm" type="button">Run to Script Checkpoint (00a)</button>
        <button id="wf-run-cp2" class="btn btn-sm" type="button">Run to Storyboard Checkpoint (02)</button>
        <button id="wf-run-full" class="btn btn-primary btn-sm" type="button">Run to Final Video (04)</button>
        <button id="wf-export-capcut" class="btn btn-sm" type="button">Export &amp; Buka Draft CapCut</button>
        <label style="display:inline-flex; gap:6px; align-items:center; font-size:13px;">
          <input id="wf-auto-shutdown" type="checkbox" style="width:auto;"> Matikan PC otomatis setelah produksi selesai
        </label>
        <button id="wf-cancel-shutdown" class="btn btn-sm" type="button" style="display:none;">Batalkan Shutdown</button>
        <span id="wf-status" class="muted"></span>
      </div>
      <div style="margin-top:10px;">
        <div style="display:flex; justify-content:space-between; font-size:12px; margin-bottom:4px;">
          <span class="muted">Progress Pipeline</span>
          <span id="wf-pct-label">${Math.round(((wf.stages || []).filter((s) => s.done).length / Math.max(1, (wf.stages || []).length)) * 100)}%</span>
        </div>
        <div style="height:8px; background:var(--border,#2a3142); border-radius:4px; overflow:hidden;">
          <div id="wf-pct-bar" style="height:100%; width:${Math.round(((wf.stages || []).filter((s) => s.done).length / Math.max(1, (wf.stages || []).length)) * 100)}%; background:var(--accent,#38bdf8); transition:width 0.3s;"></div>
        </div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h3>Checkpoint 1: Inline Script Editor (<code>narasi.txt</code>)</h3>
        <p class="muted">Jumlah kata saat ini: <strong id="wf-word-count">${scriptData.word_count}</strong></p>
        <textarea id="wf-narasi-editor" rows="10">${scriptData.narasi_text || ""}</textarea>
        <div style="margin-top:10px; display:flex; gap:8px; align-items:center;">
          <button id="wf-save-script" class="btn btn-primary btn-sm" type="button">Simpan Naskah</button>
          <span id="wf-script-msg" class="muted"></span>
        </div>
      </div>

      <div class="card">
        <h3>Preview Audio &amp; Video Final</h3>
        <div class="form-row">
          <label>Voice-Over (<code>vo.wav</code>)</label>
          ${
            wf.files.vo
              ? `<audio controls style="width:100%;" src="/api/media/episode/${selectedId}/vo.wav?t=${Date.now()}"></audio>`
              : `<p class="muted">vo.wav belum dibuat.</p>`
          }
        </div>
        <div class="form-row">
          <label>Video Final (<code>final_output.mp4</code>)</label>
          ${
            wf.files.final_video
              ? `<video controls style="width:100%; max-height:340px; border-radius:6px; background:#000;" src="/api/media/episode/${selectedId}/final_output.mp4?t=${Date.now()}"></video>`
              : `<p class="muted">final_output.mp4 belum dirender.</p>`
          }
        </div>
      </div>
    </div>

    <div class="card">
      <h3>Pipeline Log Terbaru</h3>
      <div class="log-box">${wf.recent_log || "Belum ada log eksekusi."}</div>
    </div>
  `;

  document.getElementById("wf-ep-select").addEventListener("change", (e) => {
    localStorage.setItem("videogen_selected_ep", e.target.value);
    renderWorkflowTab(container);
  });

  async function triggerRun(stopAfter) {
    const statusEl = document.getElementById("wf-status");
    const autoShutdown = Boolean(document.getElementById("wf-auto-shutdown")?.checked);
    statusEl.textContent = "Submitting job...";
    const res = await apiFetch(`/api/workflow/${selectedId}/run`, {
      method: "POST",
      body: JSON.stringify({
        start_from: document.getElementById("wf-start-from").value,
        stop_after: stopAfter,
        force: document.getElementById("wf-force").checked,
        clean_work: document.getElementById("wf-clean").checked,
        include_companions: Boolean(document.getElementById("wf-include-companions")?.checked),
        auto_shutdown: autoShutdown,
      }),
    });
    if (autoShutdown) {
      const cancelBtn = document.getElementById("wf-cancel-shutdown");
      if (cancelBtn) cancelBtn.style.display = "inline-block";
    }
    statusEl.textContent = `Job ${res.job.id} berjalan (lihat Background Jobs di bawah).`;
  }

  document.getElementById("wf-run-cp1").addEventListener("click", () => triggerRun("00a"));
  document.getElementById("wf-run-cp2").addEventListener("click", () => triggerRun("02"));
  document.getElementById("wf-run-full").addEventListener("click", () => triggerRun(null));

  document.getElementById("wf-export-capcut")?.addEventListener("click", async () => {
    const statusEl = document.getElementById("wf-status");
    statusEl.textContent = "Exporting CapCut Draft...";
    try {
      const res = await apiFetch(`/api/episodes/${selectedId}/export-capcut`, {
        method: "POST",
        body: JSON.stringify({ copy_to_capcut: true }),
      });
      statusEl.textContent = res.copied_to_capcut
        ? `CapCut Draft siap dibuka: ${res.copied_to_capcut}`
        : `CapCut Draft diekspor: ${res.draft_dir}`;
    } catch (err) {
      statusEl.textContent = `Export CapCut gagal: ${err.message}`;
    }
  });

  document.getElementById("wf-cancel-shutdown")?.addEventListener("click", async () => {
    await apiFetch("/api/system/cancel-shutdown", { method: "POST" });
    document.getElementById("wf-status").textContent = "Auto-shutdown dibatalkan.";
    document.getElementById("wf-cancel-shutdown").style.display = "none";
  });

  document.getElementById("wf-save-script").addEventListener("click", async () => {
    const text = document.getElementById("wf-narasi-editor").value;
    const res = await apiFetch(`/api/storyboard/${selectedId}/script`, {
      method: "POST",
      body: JSON.stringify({ narasi_text: text }),
    });
    document.getElementById("wf-word-count").textContent = res.word_count;
    document.getElementById("wf-script-msg").textContent = "Naskah disimpan!";
  });
}
