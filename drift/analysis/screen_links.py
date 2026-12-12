"""
analysis/screen_links.py — the screens a design page links to.

Pages link screens by id with `/screen/<id>` (an href, an onclick, a form
action...). Any such path in the page text counts.
"""

import re

_SCREEN_LINK = re.compile(r"/screen/(\d+)(?!\d)")


def screen_links(html: str) -> set[int]:
    """Ids of every screen the page links to with /screen/<id>."""
    return {int(m) for m in _SCREEN_LINK.findall(html) if int(m) > 0}
