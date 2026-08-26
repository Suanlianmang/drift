"""cli/cmd_colors.py — `drift colors ...` (P9): vendored color-combo reference."""

import argparse

from drift.db import colors as colors_db


def build_colors_subparser(sub) -> None:
    p = sub.add_parser("colors", help="Color reference commands")
    cmds = p.add_subparsers(dest="command", required=True)

    p_combos = cmds.add_parser("combos", help="List color combos")
    p_combos.add_argument("--near", default=None, help="Sort by nearest color to this hex value")
    p_combos.add_argument("--limit", type=int, default=None)

    p_near = cmds.add_parser("near", help="Find combos containing a color near this hex value")
    p_near.add_argument("hex", help="e.g. #e2725b")

    p_show = cmds.add_parser("show", help="Show one combo")
    p_show.add_argument("combo_id", type=int)


def _delta_e_76(hex_a: str, hex_b: str) -> float:
    """CIE76 Delta-E between two sRGB hex colors, via a simple sRGB->Lab conversion."""
    def to_lab(hex_color: str) -> tuple[float, float, float]:
        hex_color = hex_color.lstrip("#")
        r, g, b = (int(hex_color[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

        def to_linear(c: float) -> float:
            return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92

        r, g, b = to_linear(r), to_linear(g), to_linear(b)
        x = r * 0.4124 + g * 0.3576 + b * 0.1805
        y = r * 0.2126 + g * 0.7152 + b * 0.0722
        z = r * 0.0193 + g * 0.1192 + b * 0.9505
        x, y, z = x / 0.95047, y / 1.0, z / 1.08883

        def f(t: float) -> float:
            return t ** (1 / 3) if t > 0.008856 else (7.787 * t) + (16 / 116)

        fx, fy, fz = f(x), f(y), f(z)
        return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))

    l1, a1, b1 = to_lab(hex_a)
    l2, a2, b2 = to_lab(hex_b)
    return ((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2) ** 0.5


def dispatch_colors(args: argparse.Namespace) -> dict:
    if args.command == "combos":
        combos = colors_db.list_combos(limit=args.limit)
        if args.near:
            def min_distance(combo: dict) -> float:
                return min(_delta_e_76(args.near, c["hex"]) for c in combo["colors"])
            combos = sorted(combos, key=min_distance)
        return {"kind": "colors_combos", "combos": combos, "data": combos}

    if args.command == "near":
        combos = colors_db.list_combos()
        scored = []
        for combo in combos:
            for color in combo["colors"]:
                distance = _delta_e_76(args.hex, color["hex"])
                scored.append({"combo": combo["name"], "combo_id": combo["id"], "hex": color["hex"], "delta_e": round(distance, 1)})
        scored.sort(key=lambda r: r["delta_e"])
        top = scored[:10]
        lines = [f"=== NEAREST TO {args.hex} ==="]
        for row in top:
            lines.append(f"  ΔE={row['delta_e']:<6} {row['hex']}  in {row['combo']} (#{row['combo_id']})")
        return {"kind": "lines", "lines": lines, "data": top}

    if args.command == "show":
        combo = colors_db.get_combo(args.combo_id)
        if combo is None:
            text = f"Error: combo #{args.combo_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return {"kind": "colors_combos", "combos": [combo], "data": combo}

    text = f"Error: Unknown colors command: {args.command!r}"
    return {"kind": "error", "text": text, "data": {"error": text}}
