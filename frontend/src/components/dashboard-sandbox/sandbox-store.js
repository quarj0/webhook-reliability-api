// A browser-local, session-scoped store. An explicitly empty collection must
// never be replaced by fixtures. Version changes require an explicit migration.
const VERSION = 1;
const PREFIX = "hookstride.test-mode.v1.";

export function createSandboxStore(scope, initial, validState) {
  const key = PREFIX + scope;
  const serverSnapshot = { ready: false, persistent: true, state: initial };
  let snapshot = serverSnapshot;
  let raw = null;
  const listeners = new Set();

  function publish(next) {
    snapshot = next;
    for (const listener of listeners) listener();
  }

  function read() {
    try {
      const saved = window.localStorage.getItem(key);
      if (snapshot.ready && snapshot.persistent && saved === raw) return;
      const stored = saved === null ? null : JSON.parse(saved);
      if (stored !== null && (stored.version !== VERSION || !validState(stored.state))) {
        throw new Error("Unsupported Test Mode state");
      }
      raw = saved;
      publish({ ready: true, persistent: true, state: stored?.state ?? initial });
    } catch {
      publish({ ...snapshot, ready: true, persistent: false });
    }
  }

  function onStorage(event) {
    if (event.storageArea === window.localStorage && (event.key === key || event.key === null)) read();
  }

  return {
    getServerSnapshot: () => serverSnapshot,
    getSnapshot: () => snapshot,
    subscribe(listener) {
      listeners.add(listener);
      if (listeners.size === 1) {
        window.addEventListener("storage", onStorage);
        read();
      }
      return () => {
        listeners.delete(listener);
        if (!listeners.size) window.removeEventListener("storage", onStorage);
      };
    },
    update(updateState) {
      // Read the latest saved state before applying a mutation from this tab.
      // In memory-only mode, retain earlier changes even if writes have failed.
      if (snapshot.persistent) read();
      const state = updateState(snapshot.state);
      if (state === snapshot.state) return;
      try {
        const serialized = JSON.stringify({ version: VERSION, state });
        window.localStorage.setItem(key, serialized);
        raw = serialized;
        publish({ ready: true, persistent: true, state });
      } catch {
        publish({ ready: true, persistent: false, state });
      }
    },
  };
}
