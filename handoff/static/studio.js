/**
 * Capsule Studio controller managing real-time editor, preview, versions, and evidence.
 */

import { api } from "./api.js";
import { store } from "./state.js";
import { showToast, renderFactBadge, renderDiffViewer, escapeHtml } from "./components.js";

export class CapsuleStudio {
  constructor(container) {
    this.container = container;
    this._unsub = store.subscribe((state) => this.render(state));
  }

  render(state) {
    const active = state.activeCapsule;
    if (!active) {
      this.container.innerHTML = `
        <div class="glass-panel" style="flex: 1; display: flex; align-items: center; justify-content: center; color: var(--text-tertiary);">
          <div style="text-align: center;">
            <div style="font-size: 2rem; margin-bottom: 8px;">💎</div>
            <p>Select or generate a handoff capsule to begin.</p>
          </div>
        </div>
      `;
      return;
    }

    if (state.isCompareMode && state.diffData) {
      this.renderCompareView(active, state.diffData);
      return;
    }

    this.renderEditorView(active, state);
  }

  renderEditorView(capsule, state) {
    this.container.innerHTML = `
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
        <div>
          <h2 style="font-size: 1.25rem; font-weight: 600; letter-spacing: -0.02em;">${escapeHtml(capsule.title || "Untitled Capsule")}</h2>
          <div style="font-size: 0.8rem; color: var(--text-secondary); margin-top: 2px;">
            Goal: ${escapeHtml(capsule.goal || "None")} &bull; Version v${capsule.version || 1} &bull; ${capsule.savings_tokens || 0} tokens saved
          </div>
        </div>
        <div style="display: flex; gap: 8px;">
          <button id="btn-undo" class="glass-button" title="Undo version">↶ Undo</button>
          <button id="btn-redo" class="glass-button" title="Redo version">↷ Redo</button>
          <button id="btn-save" class="glass-button primary">Commit Version</button>
          <button id="btn-copy" class="glass-button">Copy Markdown</button>
        </div>
      </div>

      <div class="studio-grid">
        <div class="glass-panel editor-container">
          <div class="pane-header">
            <span>Markdown Source</span>
            <span id="char-count" style="font-weight: normal; font-size: 0.75rem;"></span>
          </div>
          <textarea id="capsule-editor" class="raw-editor" spellcheck="false">${escapeHtml(capsule.markdown_text || "")}</textarea>
        </div>

        <div class="glass-panel preview-container">
          <div class="pane-header">
            <span>Rendered Capsule</span>
          </div>
          <div id="capsule-preview" class="rendered-preview"></div>
        </div>
      </div>
    `;

    this.bindEditorEvents(capsule);
    this.updatePreview(capsule.markdown_text || "");
  }

  renderCompareView(capsule, diffData) {
    this.container.innerHTML = `
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
        <div>
          <h2 style="font-size: 1.25rem; font-weight: 600;">Comparing v${diffData.old_version} &rarr; v${diffData.new_version}</h2>
          <div style="font-size: 0.8rem; color: var(--text-secondary);">${escapeHtml(capsule.title || "")}</div>
        </div>
        <button id="btn-exit-compare" class="glass-button primary">Back to Studio</button>
      </div>

      <div class="glass-panel" style="flex: 1; padding: 20px; overflow-y: auto;">
        ${renderDiffViewer(diffData.line_diff, diffData.stats)}
      </div>
    `;

    document.getElementById("btn-exit-compare")?.addEventListener("click", () => {
      store.setState({ isCompareMode: false, diffData: null });
    });
  }

  bindEditorEvents(capsule) {
    const editor = document.getElementById("capsule-editor");
    if (!editor) return;

    editor.addEventListener("input", (e) => {
      this.updatePreview(e.target.value);
    });

    document.getElementById("btn-copy")?.addEventListener("click", () => {
      navigator.clipboard.writeText(editor.value);
      showToast("Capsule markdown copied to clipboard!", "success");
    });

    document.getElementById("btn-save")?.addEventListener("click", async () => {
      const note = prompt("Version change note (optional):") || "";
      try {
        const updated = await api.commitVersion(
          capsule.id,
          editor.value,
          capsule.title,
          capsule.goal,
          capsule.version,
          note
        );
        showToast("Committed new version!", "success");
        store.setState({ activeCapsule: { ...capsule, markdown_text: editor.value, version: (capsule.version || 1) + 1 } });
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  updatePreview(markdown) {
    const preview = document.getElementById("capsule-preview");
    if (!preview) return;
    preview.innerHTML = this.parseSimpleMarkdown(markdown);

    const countEl = document.getElementById("char-count");
    if (countEl) {
      countEl.textContent = `${markdown.length} chars`;
    }
  }

  parseSimpleMarkdown(text) {
    let html = escapeHtml(text);
    html = html.replace(/^### (.*$)/gim, "<h3>$1</h3>");
    html = html.replace(/^## (.*$)/gim, "<h2>$1</h2>");
    html = html.replace(/^# (.*$)/gim, "<h1>$1</h1>");
    html = html.replace(/^\> (.*$)/gim, "<blockquote>$1</blockquote>");
    html = html.replace(/\*\*(.*?)\*\*/gim, "<strong>$1</strong>");
    html = html.replace(/\*(.*?)\*/gim, "<em>$1</em>");
    html = html.replace(/`([^`]+)`/gim, "<code>$1</code>");
    html = html.replace(/\n\n/gim, "<p></p>");
    html = html.replace(/\n/gim, "<br/>");
    return html;
  }
}
