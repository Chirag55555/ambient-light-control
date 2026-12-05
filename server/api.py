"""
server/api.py
FastAPI application: REST endpoints for config management and a WebSocket
endpoint that broadcasts live LED RGB arrays to connected UI clients.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

logger = logging.getLogger("ambient.api")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = _ROOT / "config.json"
UI_DIR = _ROOT / "ui"

# ---------------------------------------------------------------------------
# Shared state (injected by main.py after construction)
# ---------------------------------------------------------------------------
# Queue that the capture loop pushes {leds, fps} dicts into.
broadcast_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=4)

# Callback invoked by POST /api/config so main.py can reinitialise components.
_on_config_change: Any = None  # Callable[[dict], None]

# Startup hook registered by main.py
_startup_hook: Any = None  # async Callable[[], None]


def register_startup_hook(hook: Any) -> None:
    """Register an async startup hook to be called when the server starts."""
    global _startup_hook
    _startup_hook = hook


# ---------------------------------------------------------------------------
# FastAPI app (lifespan-based, no deprecated on_event)
# ---------------------------------------------------------------------------

@asynccontextmanager
async def _lifespan(application: "FastAPI"):  # type: ignore[type-arg]
    """Run startup hook before serving, cleanup after shutdown."""
    if _startup_hook is not None:
        await _startup_hook()
    yield
    # shutdown: nothing to clean up server-side (main.py handles component teardown)


app = FastAPI(title="Ambient Light API", version="1.0.0", lifespan=_lifespan)


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    """Read and parse config.json."""
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_config(data: dict[str, Any]) -> None:
    """
    Atomically write config.json (write to temp, then rename).
    """
    tmp = CONFIG_PATH.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@app.get("/api/config")
async def get_config() -> dict[str, Any]:
    """Return the full current configuration."""
    return load_config()


class ConfigUpdate(BaseModel):
    model_config = {"extra": "allow"}


@app.post("/api/config")
async def post_config(update: ConfigUpdate) -> dict[str, Any]:
    """
    Partial-update config.json.
    Only the keys present in the request body are modified.
    """
    current = load_config()
    patch = update.model_dump(exclude_none=True)
    current.update(patch)
    save_config(current)
    # Notify main.py to reinitialise affected components
    if _on_config_change is not None:
        try:
            _on_config_change(current)
        except Exception as exc:
            logger.warning("Config change callback failed: %s", exc)
    return current


@app.get("/api/monitors")
async def get_monitors() -> list[dict[str, Any]]:
    """List all detected monitors."""
    try:
        import mss
        with mss.mss() as sct:
            return [
                {
                    "index": i,
                    "left": m["left"],
                    "top": m["top"],
                    "width": m["width"],
                    "height": m["height"],
                }
                for i, m in enumerate(sct.monitors)
                if i > 0
            ]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


_status: dict[str, Any] = {"fps": 0.0, "led_count": 0, "mode": "screen_sync"}


@app.get("/api/status")
async def get_status() -> dict[str, Any]:
    """Return current FPS, LED count, and active mode."""
    return _status


def update_status(fps: float, led_count: int, mode: str) -> None:
    """Called by the capture loop to keep /api/status up to date."""
    _status["fps"] = round(fps, 1)
    _status["led_count"] = led_count
    _status["mode"] = mode


# ---------------------------------------------------------------------------
# WebSocket broadcaster
# ---------------------------------------------------------------------------

_ws_clients: set[WebSocket] = set()


@app.websocket("/ws/leds")
async def ws_leds(websocket: WebSocket) -> None:
    """
    WebSocket endpoint: pushes live LED data to connected UI clients.

    Message format (JSON)::

        {"leds": [[R, G, B], ...], "fps": 29.8}
    """
    await websocket.accept()
    _ws_clients.add(websocket)
    logger.info("WS client connected. Total: %d", len(_ws_clients))
    try:
        while True:
            # Keep the connection alive; actual sends happen in _broadcaster_task
            await asyncio.sleep(10)
    except WebSocketDisconnect:
        pass
    finally:
        _ws_clients.discard(websocket)
        logger.info("WS client disconnected. Total: %d", len(_ws_clients))


async def broadcaster_task() -> None:
    """
    Coroutine that reads from broadcast_queue and fans out to all WS clients.
    Runs as a background asyncio task alongside uvicorn.
    """
    while True:
        try:
            payload = await asyncio.wait_for(broadcast_queue.get(), timeout=1.0)
        except asyncio.TimeoutError:
            continue

        if not _ws_clients:
            continue

        message = json.dumps(payload)
        dead: set[WebSocket] = set()
        for ws in list(_ws_clients):
            try:
                await ws.send_text(message)
            except Exception:
                dead.add(ws)
        _ws_clients.difference_update(dead)


# ---------------------------------------------------------------------------
# Static UI serving
# ---------------------------------------------------------------------------

@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(UI_DIR / "index.html")


app.mount("/ui", StaticFiles(directory=str(UI_DIR)), name="ui")


# ---------------------------------------------------------------------------
# Dependency injection helpers (called by main.py)
# ---------------------------------------------------------------------------

def set_config_change_callback(callback: Any) -> None:
    """Register a function to call when config is updated via POST /api/config."""
    global _on_config_change
    _on_config_change = callback
