# Design System

This document captures design decisions for this project. Edit freely above and below the markers.
The `<!-- DECISIONS-START -->` / `<!-- DECISIONS-END -->` block is managed by `drift sync-system`.

---

## Project Overview

<!-- Add project-specific context here -->

---

## Decisions

<!-- DECISIONS-START -->

| # | Type | Name | Status | Selected File | Rationale |
|---|------|------|--------|--------------|-----------|

<!-- DECISIONS-END -->

---

## Global Rules

<!-- GLOBAL-RULES-START -->
- Themable values — color, background, border, border-radius, box-shadow, font-size, font-weight — are drift params: consume them as `var(--param)` on (or inside) a `data-drift="role/variant"` element and set them with `drift elements set --key <role/variant> --param <param> --value <value>` / `drift elements approve --key <role/variant> --param <param> --scope role|global`. Never hardcode them as literals, and never declare them as a local `:root` custom property in a variant's own `<style>`. A full theme swap should need only element-param changes, not screen-file edits.
- No `var()` fallbacks (`var(--radius, 8px)`): a missing param must visibly break in the screenshot so it gets registered in drift. Layout (display, flex/grid, gap, padding, margin, width/height, position) stays in the file as plain values.
<!-- GLOBAL-RULES-END -->

---

## Guidelines

<!-- Add typography, color, spacing, and interaction guidelines here -->

---

## Component Notes

<!-- Add per-component notes here -->

---

## Pending

<!-- PENDING-START -->
<!-- PENDING-END -->
