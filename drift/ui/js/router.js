// router.js — hash router. No server rewrite rules needed: every route is
// a fragment on top of the same served index.html.

export function createRouter(routes, onChange) {
  function currentRoute() {
    const hash = location.hash.replace(/^#\/?/, "");
    const [name, query] = hash.split("?");
    const params = Object.fromEntries(new URLSearchParams(query || ""));
    return { name: name || routes.default, params };
  }

  function render() {
    const route = currentRoute();
    const view = routes[route.name] || routes[routes.default];
    onChange(route.name, view, route.params);
  }

  window.addEventListener("hashchange", render);
  return { render, navigate: (name) => { location.hash = `#/${name}`; } };
}
