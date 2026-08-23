/**
 * Reactive State Store for Handoff Portfolio.
 */

class StateStore {
  constructor() {
    this._state = {
      workspaces: [],
      currentWorkspaceId: null,
      currentWorkspace: null,
      sources: [],
      runs: [],
      capsules: [],
      activeCapsule: null,
      evidenceEdges: [],
      versions: [],
      currentVersionNumber: 1,
      isCompareMode: false,
      diffData: null,
      theme: localStorage.getItem("handoff_theme") || "auto",
    };
    this._listeners = new Set();
  }

  getState() {
    return this._state;
  }

  setState(partial) {
    this._state = { ...this._state, ...partial };
    this._notify();
  }

  subscribe(listener) {
    this._listeners.add(listener);
    return () => this._listeners.delete(listener);
  }

  _notify() {
    for (const listener of this._listeners) {
      try {
        listener(this._state);
      } catch (err) {
        console.error("State listener error:", err);
      }
    }
  }
}

export const store = new StateStore();
