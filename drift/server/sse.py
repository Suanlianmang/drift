"""
server/sse.py — live events over SSE (sse-starlette) + design-dir watcher (watchfiles).

Emits `design:["a.html",...]` (changed paths) on design file changes,
`reload` after API mutations and `elements` on element/param writes. The
client swaps the elements.css href with a cache-buster on `elements`
instead of reloading the page.
"""

import asyncio
import json
from pathlib import Path

from sse_starlette.sse import EventSourceResponse
from starlette.requests import Request
from watchfiles import awatch

from drift import paths

_clients: set[asyncio.Queue] = set()


def broadcast(event: str) -> None:
    """Queue an event for every connected client. Call from the event loop."""
    assert event, "event must not be empty"
    for queue in list(_clients):
        queue.put_nowait(event)


async def stream(_request: Request) -> EventSourceResponse:
    queue: asyncio.Queue = asyncio.Queue()
    _clients.add(queue)

    async def events():
        try:
            while True:
                yield {"data": await queue.get()}
        finally:
            _clients.discard(queue)

    return EventSourceResponse(events(), ping=1)


def design_message(files: list[str]) -> str:
    assert files, "files must not be empty"
    return "design:" + json.dumps(files)


async def watch_design_dir() -> None:
    """Broadcast changed design files, as posix paths relative to the design dir."""
    root = paths.DESIGN_DIR.resolve()
    root.mkdir(parents=True, exist_ok=True)
    async for changes in awatch(root):
        files = sorted({Path(p).relative_to(root).as_posix() for _, p in changes if Path(p).is_relative_to(root)})
        if files:
            broadcast(design_message(files))
