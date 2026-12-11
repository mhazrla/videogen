import { apiFetch } from "/app.js";

async function waitForJob(jobId, statusEl) {
  for (let i = 0; i < 60; i++) {
    await new Promise((r) => setTimeout(r, 1200));
    const res = await apiFetch(`/api/jobs/${jobId}`);
    const job = res.job;
    if (statusEl) statusEl.textContent = `${job.status} (${job.progress}%)`;
    if (job.status === "completed") return job.result;
    if (job.status === "failed") throw new Error(job.error || "Job failed");
  }
  throw new Error("Timed out waiting for brief job.");
}

export async function renderBriefStudioTab(container) {
  const [presetsRes, voicesRes, epRes] = await Promise.all([
    apiFetch("/api/briefs/presets"),
    apiFetch("/api/briefs/voices"),
    apiFetch("/api/briefs/episodes"),
  ]);
  const presets = presetsRes.presets || [];
  const voices = voicesRes.voices || [];
  const episodes = epRes.episodes || [];

  let handoff = null;
  try {
    const raw = localStorage.getItem("videogen_brief_handoff");
    if (raw) {
      handoff = JSON.parse(raw);
      localStorage.removeItem("videogen_brief_handoff");
    }
  } catch (_) {}

  const initTarget = handoff?.upload_target || "youtube_main";
  const initCanvas = handoff?.canvas_orientation || (initTarget === "youtube_shorts" ? "portrait" : "landscape");
  const initDur = handoff?.target_duration_minutes || (initTarget === "youtube_shorts" ? 0.85 : 12.0);

  container.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h3>Brief &amp; Episode Generator</h3>
        ${handoff ? `<p class="badge badge-ok" style="margin-bottom:10px;">Data dimuat dari Trend Research</p>` : ""}
        <form id="brief-gen-form">
          <div class="grid-2" style="gap:12px;">
            <div class="form-row">
              <label for="bf-target">Upload Target</label>
              <select id="bf-target">
                <option value="youtube_main" ${initTarget === "youtube_main" ? "selected" : ""}>YouTube Main (16:9)</option>
                <option value="youtube_shorts" ${initTarget === "youtube_shorts" ? "selected" : ""}>YouTube Shorts (9:16)</option>
              </select>
            </div>
            <div class="form-row">
              <label for="bf-canvas">Canvas Orientation</label>
              <select id="bf-canvas">
                <option value="landscape" ${initCanvas === "landscape" ? "selected" : ""}>Landscape (1920x1080)</option>
                <option value="portrait" ${initCanvas === "portrait" ? "selected" : ""}>Portrait (1080x1920)</option>
              </select>
            </div>
          </div>

          <div class="grid-2" style="gap:12px;">
            <div class="form-row">
              <label for="bf-preset">Style Preset</label>
              <select id="bf-preset">
                <option value="">-- Default --</option>
                ${presets.map((p) => `<option value="${p.id}">${p.name} (${p.upload_target})</option>`).join("")}
              </select>
            </div>
            <div class="form-row">
              <label for="bf-duration">Durasi Target (menit)</label>
              <input id="bf-duration" type="number" step="0.05" min="0.2" max="60" value="${initDur}">
            </div>
          </div>

          <div class="form-row">
            <label for="bf-ep-id">Episode ID (opsional, otomatis jika kosong)</label>
            <input id="bf-ep-id" type="text" placeholder="Contoh: ep03_apollo_alarm">
          </div>
          <div class="form-row">
            <label for="bf-title">Judul Episode (opsional)</label>
            <input id="bf-title" type="text" value="${handoff?.title || ""}" placeholder="Otomatis dari Gemini jika kosong">
          </div>
          <div class="form-row">
            <label for="bf-topic">Topik &amp; Sudut Pandang</label>
            <textarea id="bf-topic" rows="3" required placeholder="Jelaskan topik dokumenter secara singkat...">${handoff?.topic || ""}</textarea>
          </div>
          <div class="form-row">
            <label for="bf-hook">Hook Angle 3 Detik Pertama (opsional)</label>
            <input id="bf-hook" type="text" value="${handoff?.hook_angle || ""}" placeholder="Fakta mengejutkan untuk kalimat pembuka...">
          </div>
          <div class="form-row">
            <label for="bf-era">Era Context &amp; Keywords (pisahkan koma)</label>
            <input id="bf-era" type="text" value="${(handoff?.search_era_keywords || []).join(", ")}" placeholder="Apollo 11 1969, NASA mission control">
          </div>

          <div class="grid-2" style="gap:12px;">
            <div class="form-row">
              <label for="bf-lang">Bahasa</label>
              <select id="bf-lang">
                <option value="en">English (en)</option>
                <option value="id">Indonesia (id)</option>
              </select>
            </div>
            <div class="form-row">
              <label for="bf-voice">Suara Voice-Over (edge-tts)</label>
              <div style="display:flex; gap:6px;">
                <select id="bf-voice">
                  ${voices.map((v) => `<option value="${v.id}">${v.label}</option>`).join("")}
                </select>
                <button id="preview-voice-btn" class="btn btn-sm" type="button">Preview</button>
              </div>
              <audio id="voice-preview-audio" controls style="width:100%; margin-top:6px; display:none;"></audio>
            </div>
          </div>

          <div class="form-row" style="display:flex; gap:16px; align-items:center;">
            <label style="display:inline-flex; gap:6px; align-items:center; margin:0;">
              <input id="bf-burn-sub" type="checkbox" style="width:auto;" ${initTarget === "youtube_shorts" ? "checked" : ""}> Burn-in Subtitles
            </label>
            <label style="display:inline-flex; gap:6px; align-items:center; margin:0;">
              <input id="bf-credits" type="checkbox" style="width:auto;" ${initTarget === "youtube_shorts" ? "" : "checked"}> End Credits
            </label>
          </div>

          <button class="btn btn-primary" type="submit">Generate &amp; Create Episode Folder</button>
          <span id="bf-gen-status" class="muted" style="margin-left:10px;"></span>
        </form>
      </div>

      <div>
        <div class="card">
          <h3>Reference Style Analyzer</h3>
          <p class="muted">Paste cuplikan transkrip referensi untuk mengekstrak tone &amp; custom system prompt menjadi preset baru.</p>
          <div class="form-row">
            <textarea id="style-sample" rows="4" placeholder="Paste 1-3 paragraf transkrip dokumenter referensi..."></textarea>
          </div>
          <button id="analyze-style-btn" class="btn btn-primary" type="button">Analyze Style</button>
          <span id="style-status" class="muted" style="margin-left:10px;"></span>
          <div id="style-result" style="margin-top:12px;"></div>
        </div>

        <div class="card">
          <h3>Thumbnail / Cover Prompt Generator</h3>
          <div class="form-row">
            <label for="th-notes">Catatan Gaya Visual (opsional)</label>
            <input id="th-notes" type="text" placeholder="Contoh: high contrast, 1960s Kodachrome, dramatic shadows">
          </div>
          <button id="gen-thumbs-btn" class="btn btn-primary" type="button">Generate Thumbnail Prompts</button>
          <span id="th-status" class="muted" style="margin-left:10px;"></span>
          <div id="th-result" style="margin-top:12px;"></div>
        </div>
      </div>
    </div>

    <div class="card">
      <h3>Daftar Episode di <code>episodes/</code> (${episodes.length})</h3>
      <table>
        <thead>
          <tr><th>Episode ID</th><th>Judul</th><th>Target &amp; Kanvas</th><th>Durasi</th><th>Status</th></tr>
        </thead>
        <tbody>
          ${episodes
            .map(
              (ep) => `
            <tr>
              <td><code>${ep.episode_id}</code></td>
              <td>${ep.title}</td>
              <td><code>${ep.upload_target}</code> · <code>${ep.canvas_format}</code></td>
              <td>${ep.target_duration_minutes}m</td>
              <td>${ep.has_final_video ? '<span class="badge badge-ok">Final Video Ready</span>' : '<span class="badge badge-muted">Draft</span>'}</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;

  const targetEl = document.getElementById("bf-target");
  const canvasEl = document.getElementById("bf-canvas");
  const durEl = document.getElementById("bf-duration");
  const burnEl = document.getElementById("bf-burn-sub");
  const creditsEl = document.getElementById("bf-credits");

  targetEl.addEventListener("change", () => {
    const isShorts = targetEl.value === "youtube_shorts";
    canvasEl.value = isShorts ? "portrait" : "landscape";
    durEl.value = isShorts ? "0.85" : "15";
    burnEl.checked = isShorts;
    creditsEl.checked = !isShorts;
  });

  document.getElementById("preview-voice-btn").addEventListener("click", async () => {
    const voice = document.getElementById("bf-voice").value;
    const lang = document.getElementById("bf-lang").value;
    const res = await apiFetch("/api/briefs/voice-preview", {
      method: "POST",
      body: JSON.stringify({ voice, lang }),
    });
    const audio = document.getElementById("voice-preview-audio");
    audio.src = res.url;
    audio.style.display = "block";
    audio.play();
  });

  document.getElementById("brief-gen-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById("bf-gen-status");
    statusEl.textContent = "Queued...";
    const kwRaw = document.getElementById("bf-era").value;
    const kws = kwRaw.split(",").map((s) => s.trim()).filter(Boolean);
    try {
      const res = await apiFetch("/api/briefs/generate", {
        method: "POST",
        body: JSON.stringify({
          episode_id: document.getElementById("bf-ep-id").value.trim() || null,
          title: document.getElementById("bf-title").value.trim() || null,
          topic: document.getElementById("bf-topic").value.trim(),
          lang: document.getElementById("bf-lang").value,
          upload_target: targetEl.value,
          canvas_format: canvasEl.value,
          target_duration_minutes: Number(durEl.value),
          voice: document.getElementById("bf-voice").value,
          style_preset_id: document.getElementById("bf-preset").value || null,
          hook_angle: document.getElementById("bf-hook").value.trim() || null,
          search_era_keywords: kws.length ? kws : null,
          burn_subtitles: burnEl.checked,
          include_end_credits: creditsEl.checked,
          create_episode: true,
        }),
      });
      const out = await waitForJob(res.job.id, statusEl);
      statusEl.textContent = `Tersimpan di episodes/${out.brief.episode_id}/brief.json`;
      await renderBriefStudioTab(container);
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("analyze-style-btn").addEventListener("click", async () => {
    const statusEl = document.getElementById("style-status");
    const outEl = document.getElementById("style-result");
    statusEl.textContent = "Analyzing...";
    try {
      const res = await apiFetch("/api/briefs/analyze-style", {
        method: "POST",
        body: JSON.stringify({ transcript_sample: document.getElementById("style-sample").value }),
      });
      const data = await waitForJob(res.job.id, statusEl);
      statusEl.textContent = "Selesai!";
      outEl.innerHTML = `
        <div style="background:var(--bg-elevated); padding:10px; border-radius:6px; font-size:13px;">
          <strong>${data.suggested_name}</strong> (${data.tone})<br>
          <p class="muted">${data.custom_system_prompt}</p>
          <button id="save-analyzed-preset" class="btn btn-sm btn-primary" type="button">Simpan sebagai Custom Preset</button>
        </div>
      `;
      document.getElementById("save-analyzed-preset").addEventListener("click", async () => {
        await apiFetch("/api/briefs/presets", {
          method: "POST",
          body: JSON.stringify({
            name: data.suggested_name,
            tone: data.tone,
            custom_system_prompt: data.custom_system_prompt,
            forbidden_cliches: data.forbidden_cliches || [],
            upload_target: targetEl.value,
            canvas_format: canvasEl.value,
          }),
        });
        await renderBriefStudioTab(container);
      });
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    }
  });

  document.getElementById("gen-thumbs-btn").addEventListener("click", async () => {
    const statusEl = document.getElementById("th-status");
    const outEl = document.getElementById("th-result");
    const topic = document.getElementById("bf-topic").value.trim() || document.getElementById("bf-title").value.trim();
    if (!topic) {
      statusEl.textContent = "Isi topik terlebih dahulu.";
      return;
    }
    statusEl.textContent = "Generating...";
    try {
      const res = await apiFetch("/api/briefs/thumbnails", {
        method: "POST",
        body: JSON.stringify({
          topic,
          title: document.getElementById("bf-title").value.trim(),
          canvas_format: canvasEl.value,
          style_notes: document.getElementById("th-notes").value.trim(),
        }),
      });
      const data = await waitForJob(res.job.id, statusEl);
      statusEl.textContent = "Selesai!";
      outEl.innerHTML = `
        <div class="log-box" style="max-height:180px;">${data.txt_export}</div>
        <div style="margin-top:8px; display:flex; gap:8px;">
          <button id="dl-th-txt" class="btn btn-sm" type="button">Download .TXT</button>
          <button id="dl-th-json" class="btn btn-sm" type="button">Download Flow AI .JSON</button>
        </div>
      `;
      document.getElementById("dl-th-txt").addEventListener("click", () => {
        const blob = new Blob([data.txt_export], { type: "text/plain" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "thumbnail_prompts.txt";
        a.click();
      });
      document.getElementById("dl-th-json").addEventListener("click", () => {
        const blob = new Blob([JSON.stringify(data.flow_json, null, 2)], { type: "application/json" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "thumbnail_prompts_flow.json";
        a.click();
      });
    } catch (err) {
      statusEl.textContent = `Error: ${err.message}`;
    }
  });
}
