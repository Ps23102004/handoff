/**
 * Main application bootstrap for Handoff Portfolio.
 */

import { api } from "./api.js";
import { store } from "./state.js";
import { showToast, renderFactBadge, escapeHtml } from "./components.js";
import { CapsuleStudio } from "./studio.js";

class HandoffApp {
  constructor() {
    this.studio = null;
  }

  async init() {
    const studioContainer = document.getElementById("studio-main");
    if (studioContainer) {
      this.studio = new CapsuleStudio(studioContainer);
    }

    this.bindGlobalEvents();
    await this.loadWorkspaces();
  }

  bindGlobalEvents() {
    // New Workspace Button
    document.getElementById("btn-new-workspace")?.addEventListener("click", async () => {
      const name = prompt("Workspace name:");
      if (!name) return;
      try {
        const ws = await api.createWorkspace(name);
        showToast(`Created workspace "${ws.name}"`, "success");
        await this.loadWorkspaces();
        this.selectWorkspace(ws.id);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Theme Toggle
    document.getElementById("btn-theme-toggle")?.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") || "auto";
      const next = current === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("handoff_theme", next);
      showToast(`Theme switched to ${next}`, "info");
    });
  }

  async loadWorkspaces() {
    try {
      const list = await api.listWorkspaces();
      store.setState({ workspaces: list });
      this.renderWorkspaceList(list);

      if (list.length > 0 && !store.getState().currentWorkspaceId) {
        this.selectWorkspace(list[0].id);
      }
    } catch (err) {
      console.error("Failed to load workspaces:", err);
    }
  }

  renderWorkspaceList(workspaces) {
    const container = document.getElementById("workspace-list");
    if (!container) return;

    container.innerHTML = workspaces.map(ws => `
      <div class="glass-card workspace-item ${ws.id === store.getState().currentWorkspaceId ? 'active' : ''}" data-id="${ws.id}" style="cursor: pointer; margin-bottom: 8px;">
        <div style="font-weight: 600; font-size: 0.9rem;">${escapeHtml(ws.name)}</div>
        <div style="font-size: 0.75rem; color: var(--text-tertiary); margin-top: 2px;">
          Retention: ${ws.retention_policy}
        </div>
      </div>
    `).join("");

    container.querySelectorAll(".workspace-item").forEach(el => {
      el.addEventListener("click", () => {
        const id = el.getAttribute("data-id");
        this.selectWorkspace(id);
      });
    });
  }

  async selectWorkspace(workspaceId) {
    store.setState({ currentWorkspaceId: workspaceId });
    try {
      const [sources, capsules, runs] = await Promise.all([
        api.listSources(workspaceId),
        api.listCapsules(workspaceId),
        api.listRuns(workspaceId),
      ]);

      store.setState({
        sources,
        capsules,
        runs,
        activeCapsule: capsules.length > 0 ? capsules[0] : null,
      });

      this.renderSidebarSources(sources);
      this.renderRightDrawer(capsules[0] || null);
    } catch (err) {
      showToast(`Error loading workspace: ${err.message}`, "error");
    }
  }

  renderSidebarSources(sources) {
    const container = document.getElementById("sources-list");
    if (!container) return;

    if (sources.length === 0) {
      container.innerHTML = `<div style="font-size: 0.8rem; color: var(--text-tertiary); padding: 8px;">No transcripts ingested yet.</div>`;
      return;
    }

    container.innerHTML = sources.map(s => `
      <div style="font-size: 0.82rem; padding: 6px 8px; border-radius: var(--radius-sm); background: var(--glass-bg); margin-bottom: 4px; display: flex; justify-content: space-between;">
        <span style="font-weight: 500;">${escapeHtml(s.name)}</span>
        <span style="color: var(--text-tertiary);">${escapeHtml(s.source_type)}</span>
      </div>
    `).join("");
  }

  renderRightDrawer(capsule) {
    const evidenceContainer = document.getElementById("evidence-drawer-content");
    if (!evidenceContainer) return;

    if (!capsule) {
      evidenceContainer.innerHTML = `<div style="font-size: 0.82rem; color: var(--text-tertiary);">No evidence graph loaded.</div>`;
      return;
    }

    evidenceContainer.innerHTML = `
      <div style="margin-bottom: 16px;">
        <h3 style="font-size: 0.85rem; text-transform: uppercase; color: var(--text-secondary); margin-bottom: 8px;">Evidence Graph</h3>
        <div id="edges-list" style="display: flex; flex-direction: column; gap: 6px;">
          Loading evidence edges...
        </div>
      </div>
    `;

    api.getEvidence(capsule.id).then(edges => {
      const listEl = document.getElementById("edges-list");
      if (!listEl) return;
      if (!edges || edges.length === 0) {
        listEl.innerHTML = `<div style="font-size: 0.8rem; color: var(--text-tertiary);">Zero evidence edges recorded.</div>`;
        return;
      }
      listEl.innerHTML = edges.map(edge => `
        <div style="padding: 6px 8px; border-radius: var(--radius-sm); background: var(--glass-bg); display: flex; align-items: center; justify-content: space-between;">
          ${renderFactBadge(edge)}
          <span style="font-size: 0.75rem; color: var(--text-tertiary);">${edge.edge_hash.slice(0, 8)}</span>
        </div>
      `).join("");
    }).catch(() => {});
  }
}

// Bootstrap on DOM ready
document.addEventListener("DOMContentLoaded", () => {
  const app = new HandoffApp();
  app.init();
});
