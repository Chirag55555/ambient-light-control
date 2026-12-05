"""
main.py
Entry point for the Ambient Light application.

Starts:
  1. The 30-FPS screen capture / LED processing loop (in a ThreadPoolExecutor).
  2. The FastAPI / uvicorn web server on http://localhost:8000.
  3. The WebSocket broadcaster coroutine.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import uvicorn

from capture.screen_grabber import ScreenGrabber
from capture.zone_mapper import ZoneMapper, LEDArray
from engine.color_processor import ColorProcessor
from engine.scene_effects import SceneEffects
from output.hardware_sender import HardwareSender
from server.api import (
    app,
    broadcast_queue,
    broadcaster_task,
    update_status,
    set_config_change_callback,
    register_startup_hook,
    load_config,
    save_config,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ambient.main")

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"

# ---------------------------------------------------------------------------
# Global component references (re-created on config change)
# ---------------------------------------------------------------------------
_grabber: ScreenGrabber | None = None
_mapper: ZoneMapper | None = None
_processor: ColorProcessor | None = None
_effects: SceneEffects = SceneEffects()
_sender: HardwareSender | None = None
_cfg: dict = {}
_reinit_flag: bool = False


def _init_components(cfg: dict) -> None:
    """Initialise or reinitialise all stateful components from cfg."""
    global _grabber, _mapper, _processor, _sender, _cfg

    # Close any existing hardware connections
    if _sender is not None:
        try:
            _sender.close()
        except Exception:
            pass
    if _grabber is not None:
        try:
            _grabber.close()
        except Exception:
            pass

    _cfg = cfg
    _grabber = ScreenGrabber(
        monitor_index=cfg.get("monitor_index", 1),
        scale=cfg.get("capture_scale", 0.1),
    )
    _mapper = ZoneMapper(
        led_top=cfg.get("led_top", 30),
        led_bottom=cfg.get("led_bottom", 30),
        led_left=cfg.get("led_left", 18),
        led_right=cfg.get("led_right", 18),
    )
    _processor = ColorProcessor(
        smoothing=cfg.get("smoothing", 0.25),
        gamma=cfg.get("gamma", 2.2),
        saturation=cfg.get("saturation", 1.3),
        brightness=cfg.get("brightness", 1.0),
    )
    _sender = HardwareSender(
        target=cfg.get("output_target", "simulator"),
        wled_ip=cfg.get("wled_ip", "192.168.1.100"),
        wled_port=cfg.get("wled_port", 21324),
        serial_port=cfg.get("serial_port", "COM3"),
        serial_baud=cfg.get("serial_baud", 115200),
    )
    logger.info(
        "Components initialised | mode=%s leds=%d output=%s",
        cfg.get("mode", "screen_sync"),
        _mapper.total_leds,
        cfg.get("output_target", "simulator"),
    )


def _on_config_change(new_cfg: dict) -> None:
    """Called by the API when settings change. Updates processor params live;
    flags a full reinit for grabber/mapper/sender changes."""
    global _reinit_flag, _cfg
    _cfg = new_cfg
    # Light-weight live updates (no reinit needed)
    if _processor is not None:
        _processor.update_params(
            smoothing=new_cfg.get("smoothing"),
            gamma=new_cfg.get("gamma"),
            saturation=new_cfg.get("saturation"),
            brightness=new_cfg.get("brightness"),
        )
    # Flag a full reinit for the next capture frame
    _reinit_flag = True


# ---------------------------------------------------------------------------
# Capture loop (runs in a thread to avoid blocking the event loop)
# ---------------------------------------------------------------------------

def _capture_one_frame() -> LEDArray | None:
    """
    Execute one capture-process cycle synchronously.
    Returns the processed LEDArray or None on error.
    """
    global _reinit_flag

    if _reinit_flag:
        _reinit_flag = False
        cfg = load_config()
        _init_components(cfg)

    if _grabber is None or _mapper is None or _processor is None:
        return None

    cfg = _cfg
    mode: str = cfg.get("mode", "screen_sync")

    try:
        if mode == "screen_sync":
            frame = _grabber.grab()
            raw = _mapper.map(frame)
        else:
            n = _mapper.total_leds
            raw = _effects.get_effect(mode, n, cfg, time.monotonic())

        processed = _processor.process(raw)

        if _sender is not None:
            _sender.send(processed)

        return processed
    except Exception as exc:
        logger.warning("Frame error: %s", exc)
        return None


async def capture_loop(loop: asyncio.AbstractEventLoop, executor: ThreadPoolExecutor) -> None:
    """
    Async capture loop targeting cfg['capture_fps'] frames per second.
    Offloads the synchronous mss grab to a thread pool.
    """
    target_fps: float = _cfg.get("capture_fps", 30)
    frame_time: float = 1.0 / target_fps
    fps_window: list[float] = []

    while True:
        t0 = loop.time()

        leds = await loop.run_in_executor(executor, _capture_one_frame)

        if leds is not None:
            # Compute rolling FPS
            now = time.monotonic()
            fps_window.append(now)
            fps_window = [t for t in fps_window if now - t < 2.0]
            fps = len(fps_window) / 2.0

            # Reload mode from latest cfg
            mode = _cfg.get("mode", "screen_sync")
            update_status(fps, len(leds), mode)

            # Push to WebSocket broadcaster (non-blocking; drop oldest if full)
            payload = {"leds": list(leds), "fps": round(fps, 1)}
            try:
                broadcast_queue.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    broadcast_queue.get_nowait()
                    broadcast_queue.put_nowait(payload)
                except Exception:
                    pass

        # Throttle to target FPS
        elapsed = loop.time() - t0
        await asyncio.sleep(max(0.0, frame_time - elapsed))


# ---------------------------------------------------------------------------
# App startup / shutdown lifecycle hooks
# ---------------------------------------------------------------------------

async def _startup() -> None:
    """Start the broadcaster and capture tasks when uvicorn is ready."""
    loop = asyncio.get_event_loop()
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="capture")
    asyncio.ensure_future(broadcaster_task())
    asyncio.ensure_future(capture_loop(loop, executor))
    logger.info("Ambient Light server running → http://localhost:8000")


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main() -> None:
    cfg = load_config()
    _init_components(cfg)
    set_config_change_callback(_on_config_change)
    register_startup_hook(_startup)

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        reload=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
