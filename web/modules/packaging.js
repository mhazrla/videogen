import { apiFetch } from "/app.js";

function complianceBadge(status) {
  const s = (status || "").toUpperCase();
  if (s === "PASS") return `<span class="badge badge-ok">PASS</span>`;
  if (s === "WARN") return `<span class="badge badge-warn">WARN</span>`;
  return `<span class="badge badge-err">FAIL</span>`;
}

async function waitForJob(jobId, statusEl) {
  for (let i = 0; i < 60; i++) {
    await new Promise((r) => setTimeout(r, 1200));
    const res = await apiFetch(`/api/jobs/${jobId}`);
    const job = res.job;
    if (statusEl) statusEl.textContent = `${job.status} (${job.progress}%)`;
    if (job.status === "completed") return job.result;
    if (job.status === "failed") throw new Error(job.error || "Job failed");
  }
  throw new Error("Timed out waiting for packaging job.");
}

export async function renderPackagingTab(container) {
  const epRes = await apiFetch("/api/briefs/episodes");
  const episodes = epRes.episodes || [];
  if (!episodes.length) {
    container.innerHTML = `<div class="card"><h3>YouTube Packaging</h3><p class="muted">Belum ada episode.</p></div>`;
    return;
  }

  const savedEp = localStorage.getItem("videogen_selected_ep");
  const selectedId = episodes.some((e) => e.episode_id === savedEp)
    ? savedEp
    : episodes[0].episode_id;

  const pkgRes = await apiFetch(`/api/packaging/${selectedId}`);
  const pkg = pkgRes.package;

  container.innerHTML = `
    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px;">
        <div>
          <h3 style="margin:0;">YouTube Upload Packaging &amp; Compliance</h3>
          <span class="muted">Otomatis menyesuaikan format <code>youtube_main</code> (Chapters + Atribusi) atau <code>youtube_shorts</code> (#Shorts + Pinned Comment).</span>
        </div>
        <div style="display:flex; gap:8px; align-items:center;">
          <select id="pkg-ep-select" style="width:auto;">
            ${episodes.map((e) => `<option value="${e.episode_id}" ${e.episode_id === selectedId ? "selected" : ""}>${e.episode_id} (${e.upload_target})</option>`).join("")}
          </select>
          <button id="pkg-gen-btn" class="btn btn-primary btn-sm" type="button">Generate Upload Package</button>
        </div>
      </div>
      <div id="pkg-status" class="muted" style="margin-top:8px;"></div>
    </div>

    ${
      pkg
        ? `
      <div class="grid-2">
        <div class="card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <h3>5 Variasi Judul CTR</h3>
            <button class="btn btn-sm copy-btn" data-copy-target="pkg-titles-text" type="button">Copy</button>
          </div>
          <textarea id="pkg-titles-text" rows="6" readonly>${(pkg.titles || []).join("\n")}</textarea>

          <div style="display:flex; justify-content:space-between; align-items:center; margin-top:14px;">
            <h3>YouTube Tags (${(pkg.tags_csv || "").length}/500 chars)</h3>
            <button class="btn btn-sm copy-btn" data-copy-target="pkg-tags-text" type="button">Copy</button>
          </div>
          <textarea id="pkg-tags-text" rows="3" readonly>${pkg.tags_csv || ""}</textarea>

          <div style="display:flex; justify-content:space-between; align-items:center; margin-top:14px;">
            <h3>Pinned Comment</h3>
            <button class="btn btn-sm copy-btn" data-copy-target="pkg-pin-text" type="button">Copy</button>
          </div>
          <textarea id="pkg-pin-text" rows="4" readonly>${pkg.pinned_comment || ""}</textarea>
        </div>

        <div class="card">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <h3>Deskripsi SEO + Timestamps + Atribusi</h3>
            <button class="btn btn-sm copy-btn" data-copy-target="pkg-desc-text" type="button">Copy</button>
          </div>
          <textarea id="pkg-desc-text" rows="16" readonly>${pkg.description || ""}</textarea>
          <div style="margin-top:12px; display:flex; gap:8px;">
            <a class="btn btn-sm" href="/api/packaging/${selectedId}/export?format=md">Download .MD</a>
            <a class="btn btn-sm" href="/api/packaging/${selectedId}/export?format=json">Download .JSON</a>
          </div>
        </div>
      </div>

      <div class="card">
        <h3>Monetization &amp; Compliance Checklist</h3>
        <table>
          <thead><tr><th>Status</th><th>Item</th><th>Detail</th></tr></thead>
          <tbody>
            ${(pkg.compliance || [])
              .map(
                (c) => `
              <tr>
                <td>${complianceBadge(c.status)}</td>
                <td><strong>${c.item}</strong></td>
                <td class="muted">${c.detail}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
      `
        : `<div class="card"><p class="muted">Belum ada <code>youtube_package.json</code> untuk episode ini. Klik <strong>Generate Upload Package</strong> di atas.</p></div>`
    }
  `;

  document.getElementById("pkg-ep-select").addEventListener("change", (e) => {
    localStorage.setItem("videogen_selected_ep", e.target.value);
    renderPackagingTab(container);
  });

  document.getElementById("pkg-gen-btn").addEventListener("click", async () => {
    const statusEl = document.getElementById("pkg-status");
    statusEl.textContent = "Generating...";
    try {
      const res = await apiFetch(`/api/packaging/${selectedId}/generate`, {
        method: "POST",
        body: JSON.stringify({ force: true }),
      });
      await waitForJob(res.job.id, statusEl);
      await renderPackagingTab(container);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    }
  });

  container.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = document.getElementById(btn.dataset.copyTarget);
      if (!el) return;
      await navigator.clipboard.writeText(el.value);
      const orig = btn.textContent;
      btn.textContent = "Copied!";
      setTimeout(() => {
        btn.textContent = orig;
      }, 1200);
    });
  });
}
