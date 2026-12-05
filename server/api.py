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
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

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
broadcast_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=4)

_config_lock = threading.Lock()
_on_config_change: Any = None  # Callable[[dict], None]
_startup_hook: Any = None      # async Callable[[], None]
_shutdown_hook: Any = None     # async Callable[[], None]


def register_startup_hook(hook: Any) -> None:
    """Register an async startup hook to be called when the server starts."""
    global _startup_hook
    _startup_hook = hook


def register_shutdown_hook(hook: Any) -> None:
    """Register an async shutdown hook to be called when the server stops."""
    global _shutdown_hook
    _shutdown_hook = hook


# ---------------------------------------------------------------------------
# FastAPI app (lifespan-based)
# ---------------------------------------------------------------------------

@asynccontextmanager
async def _lifespan(application: FastAPI):
    """Run startup hook before serving, and shutdown hook on teardown."""
    if _startup_hook is not None:
        await _startup_hook()
    try:
        yield
    finally:
        if _shutdown_hook is not None:
            await _shutdown_hook()


app = FastAPI(title="Ambient Light API", version="1.0.0", lifespan=_lifespan)


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    """Read and parse config.json (thread-safe)."""
    with _config_lock:
        with CONFIG_PATH.open("r", encoding="utf-8") as f:
            return json.load(f)


def save_config(data: dict[str, Any]) -> None:
    """Atomically write config.json (write to temp, then replace)."""
    with _config_lock:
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
    """Validated partial configuration update payload."""

    model_config = {"extra": "ignore"}

    monitor_index: Optional[int] = Field(default=None, ge=1)
    led_top: Optional[int] = Field(default=None, ge=1, le=500)
    led_bottom: Optional[int] = Field(default=None, ge=1, le=500)
    led_left: Optional[int] = Field(default=None, ge=1, le=500)
    led_right: Optional[int] = Field(default=None, ge=1, le=500)
    smoothing: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    brightness: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    saturation: Optional[float] = Field(default=None, ge=0.0, le=5.0)
    gamma: Optional[float] = Field(default=None, gt=0.0, le=5.0)
    mode: Optional[
        Literal["screen_sync", "solid", "breathing", "rainbow_wave", "fire"]
    ] = None
    solid_color: Optional[list[int]] = Field(default=None, min_length=3, max_length=3)
    effect_speed: Optional[float] = Field(default=None, ge=0.05, le=10.0)
    output_target: Optional[Literal["simulator", "wled_udp", "serial"]] = None
    wled_ip: Optional[str] = Field(default=None, min_length=1, max_length=255)
    wled_port: Optional[int] = Field(default=None, ge=1, le=65535)
    serial_port: Optional[str] = Field(default=None, min_length=1, max_length=255)
    serial_baud: Optional[int] = Field(default=None, ge=300, le=4000000)
    capture_fps: Optional[int] = Field(default=None, ge=1, le=120)
    capture_scale: Optional[float] = Field(default=None, gt=0.0, le=1.0)

    @field_validator("solid_color")
    @classmethod
    def _validate_solid_color(cls, value: Optional[list[int]]) -> Optional[list[int]]:
        if value is None:
            return None
        return [max(0, min(255, int(c))) for c in value]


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
    # Notify main.py to update or reinitialise affected components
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
    return dict(_status)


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
            # Wait for client frames or disconnect so disconnect is detected immediately
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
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
