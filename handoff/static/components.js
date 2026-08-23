/**
 * Liquid Glass Reusable UI Components.
 */

export function showToast(message, type = "info", duration = 3000) {
  let container = document.getElementById("toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "toast-container";
    container.className = "toast-container";
    document.body.appendChild(container);
  }

  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.innerHTML = `
    <span>${message}</span>
  `;

  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transform = "translateY(10px)";
    setTimeout(() => toast.remove(), 300);
  }, duration);
}

export function renderFactBadge(edge) {
  const kind = edge.fact_kind || "context";
  const conf = Math.round((edge.confidence || 1.0) * 100);
  return `
    <span class="fact-badge ${kind}" title="${edge.excerpt_text || ''}">
      <span>${kind}</span>
      <span style="opacity: 0.7; font-size: 0.7em;">${conf}%</span>
    </span>
  `;
}

export function renderDiffViewer(lineDiff, stats) {
  if (!lineDiff || lineDiff.length === 0) {
    return `<div style="padding: 16px; color: var(--text-tertiary);">No differences between versions.</div>`;
  }

  const statsHtml = stats ? `
    <div style="display: flex; gap: 8px; margin-bottom: 12px; font-size: 0.82rem;">
      <span class="fact-badge decision">+${stats.additions || 0} additions</span>
      <span class="fact-badge constraint">-${stats.deletions || 0} deletions</span>
      <span class="fact-badge context">${stats.total_changes || 0} total changes</span>
    </div>
  ` : "";

  const linesHtml = lineDiff.map(item => {
    const type = item.type;
    const oldNo = item.line_no_old !== null && item.line_no_old !== undefined ? item.line_no_old : "";
    const newNo = item.line_no_new !== null && item.line_no_new !== undefined ? item.line_no_new : "";
    const prefix = type === "add" ? "+" : type === "del" ? "-" : " ";
    const safeLine = escapeHtml(item.line || "");

    return `
      <div class="diff-line ${type}">
        <span class="diff-line-num">${oldNo}</span>
        <span class="diff-line-num">${newNo}</span>
        <span style="user-select: none; margin-right: 8px; font-weight: bold;">${prefix}</span>
        <span style="flex: 1; word-break: break-all;">${safeLine}</span>
      </div>
    `;
  }).join("");

  return `
    <div>
      ${statsHtml}
      <div class="diff-container">${linesHtml}</div>
    </div>
  `;
}

export function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}
