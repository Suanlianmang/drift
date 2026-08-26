// store.js — minimal state container. Views read store.state and call
// store.subscribe(fn) to re-render on change; no reducers, no middleware.

export function createStore(initial) {
  let state = initial;
  const listeners = new Set();

  return {
    get state() {
      return state;
    },
    set(partial) {
      state = { ...state, ...partial };
      for (const listener of listeners) listener(state);
    },
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
  };
}

export const store = createStore({
  compareSelection: [], // array of {variantId, src, label}, max 4
});
