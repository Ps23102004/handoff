/**
 * REST API Client for Handoff Portfolio.
 */

export class ApiClient {
  constructor(baseUrl = "") {
    this.baseUrl = baseUrl;
  }

  async _fetch(path, options = {}) {
    const url = `${this.baseUrl}${path}`;
    const defaultHeaders = {
      "Content-Type": "application/json",
    };

    const res = await fetch(url, {
      ...options,
      headers: {
        ...defaultHeaders,
        ...(options.headers || {}),
      },
    });

    if (!res.ok) {
      let errorDetail = res.statusText;
      try {
        const data = await res.json();
        if (data && data.error) {
          errorDetail = data.error;
        }
      } catch (e) {
        // ignore json parse error
      }
      throw new Error(`API Error [${res.status}]: ${errorDetail}`);
    }

    if (res.status === 204) {
      return null;
    }
    return await res.json();
  }

  // Workspaces
  async listWorkspaces(includeArchived = false) {
    return this._fetch(`/api/workspaces?include_archived=${includeArchived}`);
  }

  async createWorkspace(name, retentionPolicy = "none") {
    return this._fetch("/api/workspaces", {
      method: "POST",
      body: JSON.stringify({ name, retention_policy: retentionPolicy }),
    });
  }

  async getWorkspace(id) {
    return this._fetch(`/api/workspaces/${encodeURIComponent(id)}`);
  }

  async updateWorkspace(id, data) {
    return this._fetch(`/api/workspaces/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  }

  async deleteWorkspace(id) {
    return this._fetch(`/api/workspaces/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  }

  // Sources & Ingestion
  async listSources(workspaceId) {
    return this._fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/sources`);
  }

  async addSource(workspaceId, name, sourceType, content) {
    return this._fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/sources`, {
      method: "POST",
      body: JSON.stringify({ name, source_type: sourceType, content }),
    });
  }

  // Runs & Capsules
  async listRuns(workspaceId) {
    return this._fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/runs`);
  }

  async listCapsules(workspaceId) {
    return this._fetch(`/api/workspaces/${encodeURIComponent(workspaceId)}/capsules`);
  }

  async getCapsule(id) {
    return this._fetch(`/api/capsules/${encodeURIComponent(id)}`);
  }

  async getEvidence(capsuleId) {
    return this._fetch(`/api/capsules/${encodeURIComponent(capsuleId)}/evidence`);
  }

  // Versions & Compare
  async listVersions(capsuleId) {
    return this._fetch(`/api/capsules/${encodeURIComponent(capsuleId)}/versions`);
  }

  async commitVersion(capsuleId, newContent, title, goal, baseVersion, changeNote = "") {
    return this._fetch(`/api/capsules/${encodeURIComponent(capsuleId)}/versions`, {
      method: "POST",
      body: JSON.stringify({
        content: newContent,
        title,
        goal,
        base_version: baseVersion,
        change_note: changeNote,
      }),
    });
  }

  async compareVersions(capsuleId, vOld, vNew) {
    return this._fetch(
      `/api/capsules/${encodeURIComponent(capsuleId)}/versions/compare?old=${vOld}&new=${vNew}`
    );
  }

  // Import Preview
  async previewTranscript(content, filename = "transcript.txt") {
    return this._fetch("/api/import/preview", {
      method: "POST",
      body: JSON.stringify({ content, filename }),
    });
  }

  // Diagnostics & Health
  async getDoctor() {
    return this._fetch("/api/doctor");
  }
}

export const api = new ApiClient();
