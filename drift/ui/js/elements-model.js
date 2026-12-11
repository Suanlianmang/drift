// elements-model.js — pure rules for grouping elements on the board. No DOM.

export const KINDS = ["colour", "type", "space", "motion", "other"];
export const KIND_LABEL = { colour: "Colour", type: "Type", space: "Space", motion: "Motion", other: "Other" };

const ROLE_KIND = {
  color: "colour", colour: "colour",
  type: "type", font: "type", text: "type", typography: "type",
  space: "space", spacing: "space", gap: "space", radius: "space",
  motion: "motion",
};

const COLOUR = /^(#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$|(rgb|rgba|hsl|hsla|oklch|oklab)\()/i;
const LENGTH = /^-?\d*\.?\d+(px|rem|em|%|vh|vw)$/;

export const isColour = (value) => COLOUR.test(String(value).trim());
export const isLength = (value) => {
  const v = String(value).trim();
  return v === "0" || LENGTH.test(v);
};

export function elementKind({ role, params }) {
  const byRole = ROLE_KIND[String(role || "").toLowerCase()];
  if (byRole) return byRole;
  const names = Object.keys(params || {});
  const values = Object.values(params || {});
  if (names.some((n) => /(ease|easing|duration)$/.test(n))) return "motion";
  if (values.length && values.every(isColour)) return "colour";
  if (names.some((n) => /^(font|size|weight|lh|line-height|letter|family)/.test(n))) return "type";
  if (values.length && values.every(isLength)) return "space";
  return "other";
}
