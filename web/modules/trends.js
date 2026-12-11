import { apiFetch } from "/app.js";

function riskBadge(risk) {
  const r = (risk || "low").toLowerCase();
  if (r === "low") return `<span class="badge badge-ok">Risk: Low</span>`;
  if (r === "medium") return `<span class="badge badge-warn">Risk: Medium</span>`;
  return `<span class="badge badge-err">Risk: High</span>`;
}

function sendToBriefStudio(idea) {
  const payload = {
    title: idea.title || "",
    topic: idea.topic || "",
    upload_target: idea.recommended_target || "youtube_main",
    canvas_orientation: idea.recommended_target === "youtube_shorts" ? "portrait" : "landscape",
    target_duration_minutes: Number(idea.recommended_duration_minutes || (idea.recommended_target === "youtube_shorts" ? 0.8 : 12.0)),
    hook_angle: idea.hook_angle || "",
    era_context: idea.era_context || "",
    search_era_keywords: idea.search_era_keywords || [],
  };
  localStorage.setItem("videogen_brief_handoff", JSON.stringify(payload));
  const briefTabBtn = document.querySelector('.nav-tab[data-tab="briefs"]');
  if (briefTabBtn) briefTabBtn.click();
}

async function waitForJob(jobId, statusEl) {
  for (let i = 0; i < 60; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    const res = await apiFetch(`/api/jobs/${jobId}`);
    const job = res.job;
    if (statusEl) {
      statusEl.textContent = `${job.status} (${job.progress}%)`;
    }
    if (job.status === "completed") return job.result;
    if (job.status === "failed") throw new Error(job.error || "Job failed");
  }
  throw new Error("Timed out waiting for trend job.");
}

export async function renderTrendsTab(container) {
  const histRes = await apiFetch("/api/trends/history");
  const history = histRes.history || [];
  const seasonal = histRes.seasonal_hooks || [];

  container.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h3>Hybrid Niche &amp; Topic Discovery</h3>
        <form id="trend-research-form">
          <div class="form-row">
            <label for="trend-seed">Kata Kunci Seed / Topik</label>
            <input id="trend-seed" type="text" placeholder="Contoh: Apollo 11, Cold War submarines, 1929 crash" required>
          </div>
          <div class="grid-2" style="gap:12px;">
            <div class="form-row">
              <label for="trend-lang">Bahasa</label>
              <select id="trend-lang">
                <option value="en">English (en)</option>
                <option value="id">Indonesia (id)</option>
              </select>
            </div>
            <div class="form-row">
              <label for="trend-target">Target Format Upload</label>
              <select id="trend-target">
                <option value="youtube_main">YouTube Main (16:9, 10-20m)</option>
                <option value="youtube_shorts">YouTube Shorts (9:16, &lt;58s)</option>
                <option value="both">Both (Campuran Main &amp; Shorts)</option>
              </select>
            </div>
          </div>
          <div class="form-row">
            <label for="trend-notes">Catatan Kompetitor / YouTube Studio (Opsional)</label>
            <textarea id="trend-notes" rows="2" placeholder="Paste judul video kompetitor atau insight audiens..."></textarea>
          </div>
          <button class="btn btn-primary" type="submit">Run Research</button>
          <span id="research-status" class="muted" style="margin-left:10px;"></span>
        </form>
      </div>

      <div class="card">
        <h3>Niche Checker &amp; Momentum Sejarah (1-3 Bulan)</h3>
        <form id="niche-check-form" style="margin-bottom:16px;">
          <div class="form-row">
            <label for="niche-input">Cek Kelayakan Niche Spesifik</label>
            <input id="niche-input" type="text" placeholder="Contoh: Forgotten 1960s NASA women engineers" required>
          </div>
          <button class="btn btn-primary" type="submit">Check Niche</button>
          <span id="niche-status" class="muted" style="margin-left:10px;"></span>
        </form>
        <div>
          <strong style="font-size:13px;">Kalender Momentum Sejarah Terdekat:</strong>
          <ul style="margin:6px 0 0 18px; padding:0; font-size:12px; color:var(--text-secondary);">
            ${seasonal.slice(0, 4).map((h) => `<li><b>${h.month}:</b> ${h.theme}</li>`).join("")}
          </ul>
        </div>
      </div>
    </div>

    <div id="trend-results-area"></div>

    <div class="card">
      <h3>Riwayat Riset (${history.length})</h3>
      ${
        history.length
          ? `<table>
              <thead>
                <tr><th>Tipe</th><th>Query</th><th>Bahasa</th><th>Hasil</th><th>Aksi</th></tr>
              </thead>
              <tbody>
                ${history
                  .map(
                    (h) => `
                  <tr>
                    <td><span class="badge badge-muted">${h.type}</span></td>
                    <td><strong>${h.seed || h.niche}</strong></td>
                    <td>${h.lang}</td>
                    <td>${h.type === "research" ? `${(h.ideas || []).length} ide` : `Score: ${h.analysis?.overall_score || "-"}/100`}</td>
                    <td>
                      <button class="btn btn-sm view-hist-btn" data-id="${h.id}" type="button">Lihat</button>
                      <button class="btn btn-sm btn-danger del-hist-btn" data-id="${h.id}" type="button">Hapus</button>
                    </td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>`
          : `<p class="muted">Belum ada riwayat riset.</p>`
      }
    </div>
  `;

  const resultsArea = document.getElementById("trend-results-area");

  function renderRecord(record) {
    if (!record) return;
    if (record.type === "research") {
      const ideas = record.ideas || [];
      resultsArea.innerHTML = `
        <div class="card">
          <h3>Hasil Riset: "${record.seed}"</h3>
          <p class="muted">Sinyal Autocomplete: ${(record.autocomplete_signals || []).slice(0, 6).join(", ") || "Offline/None"}</p>
          <table>
            <thead>
              <tr><th>Judul &amp; Angle</th><th>Skor</th><th>Format</th><th>Aksi</th></tr>
            </thead>
            <tbody>
              ${ideas
                .map(
                  (idea, idx) => `
                <tr>
                  <td>
                    <strong>${idea.title}</strong><br>
                    <span class="muted">${idea.topic}</span><br>
                    <small class="muted">Hook: ${idea.hook_angle || "-"}</small>
                  </td>
                  <td>
                    CTR: <b>${idea.ctr_score}</b><br>
                    Archive: <b>${idea.archive_score}</b><br>
                    ${riskBadge(idea.copyright_risk)}
                  </td>
                  <td><code>${idea.recommended_target}</code><br><small>${idea.recommended_duration_minutes}m</small></td>
                  <td><button class="btn btn-sm btn-primary send-brief-btn" data-idx="${idx}" type="button">Send to Brief Studio</button></td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      `;
      resultsArea.querySelectorAll(".send-brief-btn").forEach((btn) => {
        btn.addEventListener("click", () => sendToBriefStudio(ideas[Number(btn.dataset.idx)]));
      });
    } else if (record.type === "niche_check") {
      const a = record.analysis || {};
      const angles = a.episode_angles || [];
      resultsArea.innerHTML = `
        <div class="card">
          <h3>Niche Check: "${a.niche || record.niche}" — Score ${a.overall_score}/100</h3>
          <p>Archive Strength: <b>${a.archive_strength}</b> · ${riskBadge(a.copyright_risk)} · Format: <code>${a.recommended_target}</code></p>
          <p class="muted">${a.competition_gap || ""}<br>${a.archive_assessment || ""}</p>
          <table>
            <thead><tr><th>Ide Episode Turunan</th><th>Format</th><th>Aksi</th></tr></thead>
            <tbody>
              ${angles
                .map(
                  (ep, idx) => `
                <tr>
                  <td><strong>${ep.title}</strong><br><span class="muted">${ep.topic}</span></td>
                  <td><code>${ep.recommended_target}</code> (${ep.recommended_duration_minutes}m)</td>
                  <td><button class="btn btn-sm btn-primary send-angle-btn" data-idx="${idx}" type="button">Send to Brief Studio</button></td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      `;
      resultsArea.querySelectorAll(".send-angle-btn").forEach((btn) => {
        btn.addEventListener("click", () => sendToBriefStudio(angles[Number(btn.dataset.idx)]));
      });
    }
  }

  if (history.length) renderRecord(history[0]);

  document.getElementById("trend-research-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById("research-status");
    statusEl.textContent = "Queued...";
    try {
      const res = await apiFetch("/api/trends/research", {
        method: "POST",
        body: JSON.stringify({
          seed: document.getElementById("trend-seed").value,
          lang: document.getElementById("trend-lang").value,
          target: document.getElementById("trend-target").value,
          competitor_notes: document.getElementById("trend-notes").value,
        }),
      });
      const record = await waitForJob(res.job.id, statusEl);
      statusEl.textContent = "Selesai!";
      renderRecord(record);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("niche-check-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById("niche-status");
    statusEl.textContent = "Queued...";
    try {
      const res = await apiFetch("/api/trends/check", {
        method: "POST",
        body: JSON.stringify({
          niche: document.getElementById("niche-input").value,
          lang: document.getElementById("trend-lang").value,
        }),
      });
      const record = await waitForJob(res.job.id, statusEl);
      statusEl.textContent = "Selesai!";
      renderRecord(record);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    }
  });

  container.querySelectorAll(".view-hist-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const found = history.find((h) => h.id === btn.dataset.id);
      if (found) renderRecord(found);
    });
  });

  container.querySelectorAll(".del-hist-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await apiFetch(`/api/trends/history/${btn.dataset.id}`, { method: "DELETE" });
      await renderTrendsTab(container);
    });
  });
}
