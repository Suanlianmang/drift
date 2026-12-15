// board/view-url.js — where "open in a new tab" goes for a design file. A file of a screen type opens
// in the centred viewer (ui/view.html) at the type's size; a file with no known size (a component, or
// a flow tile) opens as the raw page.

// The lane (screen type: {name, width, height, variant_ids}) of the variant whose file is `file`.
export function laneOfFile(entity, file) {
  const variant = (entity.variants || []).find((v) => v.file === file);
  if (!variant) return null;
  return (entity.lanes || []).find((l) => l.variant_ids.includes(variant.id)) || null;
}

export function openUrl(file, lane) {
  if (!lane) return `/design/${file}`;
  const q = new URLSearchParams({ file, w: lane.width, h: lane.height });
  return `/ui/view.html?${q}`;
}
