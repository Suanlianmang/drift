"""
capture/sheet.py — pure HTML builder for the /compare contact-sheet page.

The server renders this as a live page of iframes; one Chrome capture
(capture/chrome.py) turns it into a single stitched PNG. No PNG-stitching
library involved.
"""

_SHEET_TEMPLATE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>drift compare</title>
<style>
  body {{ margin: 0; padding: 24px; background: #f5f3ee; font-family: -apple-system, sans-serif; }}
  .grid {{ display: grid; grid-template-columns: repeat({columns}, 1fr); gap: 24px; }}
  .cell {{ background: #fff; border: 1px solid #ddd; border-radius: 8px; overflow: hidden; }}
  .cell iframe {{ width: 100%; height: 480px; border: 0; display: block; }}
  .label {{ padding: 8px 12px; font-size: 13px; color: #333; border-top: 1px solid #eee; }}
</style>
</head>
<body>
<div class="grid">
{cells}
</div>
</body>
</html>
"""

_CELL_TEMPLATE = """  <div class="cell">
    <iframe src="{src}"></iframe>
    <div class="label">{label}</div>
  </div>"""


def render_compare_sheet(entries: list[dict]) -> str:
    """Build the compare contact-sheet HTML.

    entries: [{"src": "/design/foo.html", "label": "Foo v2"}, ...], max 4.
    """
    assert isinstance(entries, list), f"entries must be a list: {type(entries)!r}"
    assert 1 <= len(entries) <= 4, f"compare supports 1-4 entries, got {len(entries)}"

    columns = 2 if len(entries) > 1 else 1
    cells = "\n".join(
        _CELL_TEMPLATE.format(src=_escape(e["src"]), label=_escape(e["label"]))
        for e in entries
    )
    return _SHEET_TEMPLATE.format(columns=columns, cells=cells)


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )
