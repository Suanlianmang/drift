// view.js — ui/view.html?file=<file>&w=<width>&h=<height>: one design file in its own tab. The page
// sits in an iframe at its screen type's size, centred in the window both ways and scaled down only
// when the window is smaller (the same fit as play.js). It reloads when the file changes.

import { h, mount } from "/ui/js/dom.js";
import { connectSSE } from "/ui/js/sse.js";

const params = new URLSearchParams(location.search);
const file = params.get("file");
const width = Number(params.get("w"));
const height = Number(params.get("h"));
const root = document.getElementById("view");

function fitFrame(iframe) {
  const s = Math.min(1, (innerWidth - 32) / width, (innerHeight - 32) / height);
  iframe.style.setProperty("--s", s);
}

function start() {
  if (!file || !(width > 0) || !(height > 0)) return mount(root, h("p", { class: "play-missing" }, "No file or size given."));
  document.title = file;
  const iframe = h("iframe", { class: "play-frame", src: `/design/${file}`, title: file });
  Object.assign(iframe.style, { width: `${width}px`, height: `${height}px` });
  mount(root, iframe);
  fitFrame(iframe);
  window.addEventListener("resize", () => fitFrame(iframe));
  connectSSE((msg) => {
    if (msg.kind === "design" && msg.files.includes(file)) iframe.contentWindow?.location.reload();
  });
}
start();
