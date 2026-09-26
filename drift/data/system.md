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
- Any visual property that could recur across screens (color, shadow, border-radius, spacing) must be authored as a `data-drift="role/variant"` element identity and resolved via `drift elements approve --scope role|global` — never hardcoded as a literal, and never declared as a local `:root` custom property inside a variant's own `<style>` block. A full theme swap (e.g. modern → retro) should be achievable by changing element params at global/role scope, not by editing every screen file.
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
