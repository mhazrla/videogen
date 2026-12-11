import { renderBriefStudioTab } from "/modules/brief_studio.js";
import { renderPackagingTab } from "/modules/packaging.js";
import { renderSettingsTab } from "/modules/settings.js";
import { renderStoryboardTab } from "/modules/storyboard.js";
import { renderTrendsTab } from "/modules/trends.js";
import { renderWorkflowTab } from "/modules/workflow.js";

const tabContent = document.getElementById("tab-content");
const navTabs = document.getElementById("nav-tabs");
const themeBtn = document.getElementById("theme-toggle");
const poolPill = document.getElementById("pool-pill");
const jobDrawer = document.getElementById("job-drawer");
const jobDrawerToggle = document.getElementById("job-drawer-toggle");
const jobDrawerBody = document.getElementById("job-drawer-body");
const jobSummary = document.getElementById("job-summary");
const jobArrow = document.getElementById("job-drawer-arrow");

let activeTab = "settings";

export async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("videogen_theme", theme);
  themeBtn.textContent = theme === "dark" ? "Light Mode" : "Dark Mode";
}

themeBtn.addEventListener("click", async () => {
  const current = document.documentElement.getAttribute("data-theme") || "dark";
  const next = current === "dark" ? "light" : "dark";
  applyTheme(next);
  try {
    await apiFetch("/api/settings", {
      method: "POST",
      body: JSON.stringify({ theme: next }),
    });
  } catch (_) {}
});

function renderPlaceholderTab(title, phaseHint) {
  tabContent.innerHTML = `
    <div class="card">
      <h2>${title}</h2>
      <p class="muted">Modul ini akan diaktifkan pada <strong>${phaseHint}</strong>. Gunakan tab <strong>Settings &amp; API Keys</strong> untuk mengelola Gemini Key Pool sekarang.</p>
    </div>
  `;
}

async function renderActiveTab() {
  if (activeTab === "settings") {
    await renderSettingsTab(tabContent, refreshTopStatus);
  } else if (activeTab === "trends") {
    await renderTrendsTab(tabContent);
  } else if (activeTab === "briefs") {
    await renderBriefStudioTab(tabContent);
  } else if (activeTab === "workflow") {
    await renderWorkflowTab(tabContent);
  } else if (activeTab === "storyboard") {
    await renderStoryboardTab(tabContent);
  } else if (activeTab === "packaging") {
    await renderPackagingTab(tabContent);
  }
}

navTabs.addEventListener("click", (e) => {
  const btn = e.target.closest(".nav-tab");
  if (!btn) return;
  document.querySelectorAll(".nav-tab").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  activeTab = btn.dataset.tab;
  renderActiveTab();
});

jobDrawerToggle.addEventListener("click", () => {
  jobDrawer.classList.toggle("open");
  jobArrow.textContent = jobDrawer.classList.contains("open") ? "▼ Tutup" : "▲ Buka";
});

export async function refreshTopStatus() {
  try {
    const data = await apiFetch("/api/health");
    poolPill.textContent = `Gemini Keys: ${data.keys_configured} | Active Jobs: ${data.active_jobs}`;
  } catch (_) {
    poolPill.textContent = "Server Offline";
  }
}

async function refreshJobsDrawer() {
  try {
    const data = await apiFetch("/api/jobs?limit=10");
    const jobs = data.jobs || [];
    const running = jobs.filter((j) => j.status === "running" || j.status === "queued").length;
    jobSummary.textContent = jobs.length
      ? `${running} berjalan · ${jobs.length} total riwayat`
      : "Belum ada job.";

    if (!jobs.length) {
      jobDrawerBody.innerHTML = `<p class="muted">Belum ada background job yang dijalankan.</p>`;
      return;
    }

    jobDrawerBody.innerHTML = jobs
      .map((j) => {
        const cls =
          j.status === "completed"
            ? "badge-ok"
            : j.status === "failed"
            ? "badge-err"
            : j.status === "running"
            ? "badge-warn"
            : "badge-muted";
        const logs = (j.logs || []).slice(-8).join("\n");
        return `
          <div style="margin-bottom: 12px; padding-bottom: 10px; border-bottom: 1px solid var(--border);">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
              <span><strong>${j.title}</strong> <span class="muted">(${j.id})</span></span>
              <span><span class="badge ${cls}">${j.status}</span> <span class="muted">${j.progress}%</span></span>
            </div>
            <div class="log-box">${logs || "No logs yet."}</div>
          </div>
        `;
      })
      .join("");
  } catch (_) {}
}

(async function init() {
  const savedTheme = localStorage.getItem("videogen_theme") || "dark";
  applyTheme(savedTheme);
  await refreshTopStatus();
  await renderActiveTab();
  await refreshJobsDrawer();
  setInterval(() => {
    refreshTopStatus();
    refreshJobsDrawer();
  }, 4000);
})();
