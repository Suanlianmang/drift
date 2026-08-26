"""
analysis/contrast.py — WCAG contrast ratio over hex color pairs.

Convention-driven (P8/D3): checks params named fg/bg or text/surface by
default; --pair a:b overrides. No pairs table, pure math.
"""

DEFAULT_PAIR_NAMES = (("fg", "bg"), ("text", "surface"))

_WCAG_AA_NORMAL = 4.5
_WCAG_AA_LARGE = 3.0


def _srgb_channel_to_linear(channel_byte: int) -> float:
    c = channel_byte / 255.0
    if c <= 0.03928:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    """WCAG relative luminance of a #rrggbb color, in [0, 1]."""
    hex_color = hex_color.lstrip("#")
    assert len(hex_color) == 6, f"hex_color must be 6 hex digits: {hex_color!r}"
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (0, 2, 4))
    r_lin, g_lin, b_lin = (_srgb_channel_to_linear(v) for v in (r, g, b))
    return 0.2126 * r_lin + 0.7152 * g_lin + 0.0722 * b_lin


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """WCAG contrast ratio between two colors, always >= 1.0."""
    lum_a = relative_luminance(hex_a)
    lum_b = relative_luminance(hex_b)
    lighter = max(lum_a, lum_b)
    darker = min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def check_pair(fg_hex: str, bg_hex: str, large_text: bool = False) -> dict:
    """Return {ratio, threshold, passes} for one fg/bg pair against WCAG AA."""
    ratio = contrast_ratio(fg_hex, bg_hex)
    threshold = _WCAG_AA_LARGE if large_text else _WCAG_AA_NORMAL
    return {"ratio": round(ratio, 2), "threshold": threshold, "passes": ratio >= threshold}


def find_pairs_in_params(params: dict[str, str], pair_names=DEFAULT_PAIR_NAMES) -> list[tuple[str, str]]:
    """Find (fg_value, bg_value) hex pairs present in a param dict, by convention."""
    found = []
    for fg_name, bg_name in pair_names:
        if fg_name in params and bg_name in params:
            found.append((params[fg_name], params[bg_name]))
    return found
