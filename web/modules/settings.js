import { apiFetch } from "/app.js";

function statusBadge(status, cooldownSec) {
  if (status === "ready") return `<span class="badge badge-ok">Ready</span>`;
  if (status === "cooldown") return `<span class="badge badge-warn">Cooldown (${cooldownSec}s)</span>`;
  if (status === "invalid") return `<span class="badge badge-err">Invalid (401/403)</span>`;
  return `<span class="badge badge-muted">${status}</span>`;
}

export async function renderSettingsTab(container, onStatusChange) {
  const [settingsRes, keysRes] = await Promise.all([
    apiFetch("/api/settings"),
    apiFetch("/api/keys"),
  ]);
  const settings = settingsRes.settings;
  const keys = keysRes.keys || [];

  container.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h3>Tambah Gemini API Key</h3>
        <form id="add-key-form">
          <div class="form-row">
            <label for="key-label">Nama / Label Akun</label>
            <input id="key-label" type="text" placeholder="Contoh: Akun Google Utama" required>
          </div>
          <div class="form-row">
            <label for="key-secret">Gemini API Key (disimpan lokal di data/gemini_keys.json)</label>
            <input id="key-secret" type="password" placeholder="AIza..." required>
          </div>
          <div class="form-row">
            <label for="key-priority">Prioritas (angka lebih kecil = dipakai lebih dulu)</label>
            <input id="key-priority" type="number" value="10" min="1" max="100">
          </div>
          <div class="form-row">
            <label for="key-model">Model Override (opsional; kosongkan = pakai Primary Model global)</label>
            <input id="key-model" type="text" placeholder="Contoh: gemini-2.5-flash">
          </div>
          <button class="btn btn-primary" type="submit">Simpan API Key</button>
        </form>
      </div>

      <div class="card">
        <h3>Routing &amp; Model Fallback</h3>
        <form id="settings-form">
          <div class="form-row">
            <label for="routing-mode">Mode Routing Key Pool</label>
            <select id="routing-mode">
              <option value="priority_failover" ${settings.routing_mode === "priority_failover" ? "selected" : ""}>Priority Failover</option>
              <option value="round_robin" ${settings.routing_mode === "round_robin" ? "selected" : ""}>Round-Robin</option>
            </select>
          </div>
          <div class="form-row">
            <label for="primary-model">Primary Gemini Model</label>
            <input id="primary-model" type="text" value="${settings.primary_model || "gemini-3.5-flash-lite"}">
          </div>
          <div class="form-row">
            <label for="fallback-models">Fallback Models (pisahkan dengan koma)</label>
            <input id="fallback-models" type="text" value="${(settings.fallback_models || []).join(", ")}">
          </div>
          <div class="form-row">
            <label for="gemini-tts-model">Gemini TTS Model (<code>GEMINI_TTS_MODEL</code>)</label>
            <input id="gemini-tts-model" type="text" value="${settings.gemini_tts_model || "gemini-3.8-flash-tts"}">
          </div>
          <div class="form-row">
            <label for="cooldown-sec">Cooldown Error 429/5xx (detik)</label>
            <input id="cooldown-sec" type="number" value="${settings.cooldown_seconds || 60}" min="10" max="600">
          </div>
          <button class="btn btn-primary" type="submit">Simpan Pengaturan</button>
          <span id="settings-msg" class="muted" style="margin-left: 10px;"></span>
        </form>
      </div>
    </div>

    <div class="card">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
        <h3 style="margin:0;">Daftar Gemini API Keys (Masked)</h3>
        <button id="reset-pool-btn" class="btn btn-sm" type="button">Reset Cooldown / Invalid State</button>
      </div>
      <table>
        <thead>
          <tr>
            <th>Prioritas</th>
            <th>Label</th>
            <th>API Key</th>
            <th>Model</th>
            <th>Status</th>
            <th>Sukses / Error</th>
            <th>Aksi</th>
          </tr>
        </thead>
        <tbody>
          ${
            keys.length
              ? keys
                  .map(
                    (k) => `
              <tr>
                <td>${k.priority}</td>
                <td><strong>${k.label}</strong></td>
                <td><code>${k.api_key_masked}</code></td>
                <td><code>${k.model || "(Global)"}</code></td>
                <td>${statusBadge(k.runtime_status, k.cooldown_remaining_sec)}</td>
                <td>${k.success_count} / ${k.error_count}</td>
                <td>
                  <button class="btn btn-sm edit-key-btn" data-id="${k.id}" type="button">Edit</button>
                  <button class="btn btn-sm test-key-btn" data-id="${k.id}" type="button">Test Health</button>
                  <button class="btn btn-sm toggle-key-btn" data-id="${k.id}" data-enabled="${k.enabled}" type="button">${k.enabled ? "Disable" : "Enable"}</button>
                  <button class="btn btn-sm btn-danger del-key-btn" data-id="${k.id}" type="button">Hapus</button>
                  <span class="muted key-test-result" id="test-res-${k.id}"></span>
                </td>
              </tr>`
                  )
                  .join("")
              : `<tr><td colspan="7" class="muted">Belum ada key di data/gemini_keys.json. Tambahkan di atas, atau sistem akan fallback ke .env / Ollama.</td></tr>`
          }
        </tbody>
      </table>
    </div>

    <div class="card" id="edit-key-card" style="display:none;">
      <h3>Edit Gemini API Key</h3>
      <form id="edit-key-form">
        <input id="edit-key-id" type="hidden">
        <div class="grid-2">
          <div class="form-row">
            <label for="edit-key-label">Nama / Label Akun</label>
            <input id="edit-key-label" type="text" required>
          </div>
          <div class="form-row">
            <label for="edit-key-priority">Prioritas</label>
            <input id="edit-key-priority" type="number" min="1" max="100" required>
          </div>
          <div class="form-row">
            <label for="edit-key-secret">API Key Baru (kosongkan jika tidak ingin mengubah)</label>
            <input id="edit-key-secret" type="password" placeholder="AIza... (biarkan kosong untuk mempertahankan key lama)">
          </div>
          <div class="form-row">
            <label for="edit-key-model">Model Override (kosongkan = pakai Primary Model global)</label>
            <input id="edit-key-model" type="text" placeholder="Contoh: gemini-2.5-flash">
          </div>
        </div>
        <div style="display:flex; gap:8px; align-items:center;">
          <button class="btn btn-primary" type="submit">Simpan Perubahan</button>
          <button class="btn" id="cancel-edit-key-btn" type="button">Batal</button>
          <span id="edit-key-msg" class="muted"></span>
        </div>
      </form>
    </div>
  `;

  document.getElementById("add-key-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiFetch("/api/keys", {
      method: "POST",
      body: JSON.stringify({
        label: document.getElementById("key-label").value,
        api_key: document.getElementById("key-secret").value,
        priority: Number(document.getElementById("key-priority").value),
        model: document.getElementById("key-model").value.trim(),
      }),
    });
    if (onStatusChange) await onStatusChange();
    await renderSettingsTab(container, onStatusChange);
  });

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fallbacks = document
      .getElementById("fallback-models")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        routing_mode: document.getElementById("routing-mode").value,
        primary_model: document.getElementById("primary-model").value.trim(),
        fallback_models: fallbacks,
        gemini_tts_model: document.getElementById("gemini-tts-model").value.trim(),
        cooldown_seconds: Number(document.getElementById("cooldown-sec").value),
      }),
    });
    document.getElementById("settings-msg").textContent = "Tersimpan!";
  });

  document.getElementById("reset-pool-btn").addEventListener("click", async () => {
    await apiFetch("/api/keys/reset", { method: "POST" });
    await renderSettingsTab(container, onStatusChange);
  });

  container.querySelectorAll(".test-key-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      const outEl = document.getElementById(`test-res-${id}`);
      outEl.textContent = "Testing...";
      try {
        const res = await apiFetch(`/api/keys/${id}/test`, { method: "POST" });
        outEl.textContent = res.ok ? `OK (${res.latency_ms}ms)` : `FAIL: ${res.message}`;
      } catch (err) {
        outEl.textContent = `ERR: ${err.message}`;
      }
    });
  });

  container.querySelectorAll(".toggle-key-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      const currentlyEnabled = btn.dataset.enabled === "true";
      await apiFetch(`/api/keys/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !currentlyEnabled }),
      });
      await renderSettingsTab(container, onStatusChange);
    });
  });

  container.querySelectorAll(".del-key-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await apiFetch(`/api/keys/${btn.dataset.id}`, { method: "DELETE" });
      if (onStatusChange) await onStatusChange();
      await renderSettingsTab(container, onStatusChange);
    });
  });

  const editCard = document.getElementById("edit-key-card");
  container.querySelectorAll(".edit-key-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = keys.find((item) => item.id === btn.dataset.id);
      if (!k) return;
      document.getElementById("edit-key-id").value = k.id;
      document.getElementById("edit-key-label").value = k.label || "";
      document.getElementById("edit-key-priority").value = k.priority ?? 10;
      document.getElementById("edit-key-secret").value = "";
      document.getElementById("edit-key-model").value = k.model || "";
      document.getElementById("edit-key-msg").textContent = "";
      editCard.style.display = "block";
      editCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  });

  document.getElementById("cancel-edit-key-btn").addEventListener("click", () => {
    editCard.style.display = "none";
  });

  document.getElementById("edit-key-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = document.getElementById("edit-key-id").value;
    const payload = {
      label: document.getElementById("edit-key-label").value.trim(),
      priority: Number(document.getElementById("edit-key-priority").value),
      model: document.getElementById("edit-key-model").value.trim(),
    };
    const newSecret = document.getElementById("edit-key-secret").value.trim();
    if (newSecret) {
      payload.api_key = newSecret;
    }
    await apiFetch(`/api/keys/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
    if (onStatusChange) await onStatusChange();
    await renderSettingsTab(container, onStatusChange);
  });
}
