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
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import uvicorn

from capture.screen_grabber import ScreenGrabber
from capture.zone_mapper import LEDArray, ZoneMapper
from engine.color_processor import ColorProcessor
from engine.scene_effects import SceneEffects
from output.hardware_sender import HardwareSender
from server.api import (
    app,
    broadcast_queue,
    broadcaster_task,
    load_config,
    register_shutdown_hook,
    register_startup_hook,
    set_config_change_callback,
    update_status,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ambient.main")

# Keys that require reinitialising grabber / mapper / hardware sender
_HARDWARE_KEYS = (
    "monitor_index",
    "capture_scale",
    "led_top",
    "led_bottom",
    "led_left",
    "led_right",
    "output_target",
    "wled_ip",
    "wled_port",
    "serial_port",
    "serial_baud",
)

# ---------------------------------------------------------------------------
# Global component references (protected by _state_lock)
# ---------------------------------------------------------------------------
_state_lock = threading.Lock()
_grabber: ScreenGrabber | None = None
_mapper: ZoneMapper | None = None
_processor: ColorProcessor | None = None
_effects: SceneEffects = SceneEffects()
_sender: HardwareSender | None = None
_cfg: dict[str, Any] = {}
_hw_snapshot: dict[str, Any] = {}
_reinit_flag: bool = False

_executor: ThreadPoolExecutor | None = None
_bg_tasks: list[asyncio.Task[Any]] = []


def _close_components() -> None:
    """Safely close grabber and hardware sender resources."""
    global _grabber, _sender
    if _sender is not None:
        try:
            _sender.close()
        except Exception:
            pass
        _sender = None
    if _grabber is not None:
        try:
            _grabber.close()
        except Exception:
            pass
        _grabber = None


def _init_components(cfg: dict[str, Any]) -> None:
    """Initialise or reinitialise all stateful components from cfg."""
    global _grabber, _mapper, _processor, _sender, _cfg, _hw_snapshot

    with _state_lock:
        _close_components()
        _cfg = dict(cfg)
        _hw_snapshot = {k: cfg.get(k) for k in _HARDWARE_KEYS}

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


def _on_config_change(new_cfg: dict[str, Any]) -> None:
    """
    Called by the API when settings change.
    Updates colour-processor parameters live and only triggers a full hardware
    reinit when monitor, LED geometry, or output-target keys actually change.
    """
    global _reinit_flag, _cfg

    with _state_lock:
        _cfg = dict(new_cfg)
        if _processor is not None:
            _processor.update_params(
                smoothing=new_cfg.get("smoothing"),
                gamma=new_cfg.get("gamma"),
                saturation=new_cfg.get("saturation"),
                brightness=new_cfg.get("brightness"),
            )
        new_hw = {k: new_cfg.get(k) for k in _HARDWARE_KEYS}
        if new_hw != _hw_snapshot:
            _reinit_flag = True


# ---------------------------------------------------------------------------
# Capture loop (runs in a single dedicated worker thread)
# ---------------------------------------------------------------------------

def _capture_one_frame() -> tuple[LEDArray, str] | None:
    """
    Execute one capture-process cycle synchronously.
    Returns (processed LEDArray, mode) or None on error.
    """
    global _reinit_flag

    with _state_lock:
        should_reinit = _reinit_flag
        if should_reinit:
            _reinit_flag = False

    if should_reinit:
        cfg = load_config()
        _init_components(cfg)

    with _state_lock:
        grabber = _grabber
        mapper = _mapper
        processor = _processor
        sender = _sender
        cfg = dict(_cfg)

    if grabber is None or mapper is None or processor is None:
        return None

    mode: str = cfg.get("mode", "screen_sync")

    try:
        if mode == "screen_sync":
            frame = grabber.grab()
            raw = mapper.map(frame)
        else:
            n = mapper.total_leds
            raw = _effects.get_effect(mode, n, cfg, time.monotonic())

        processed = processor.process(raw)

        if sender is not None:
            sender.send(processed)

        return processed, mode
    except Exception as exc:
        logger.warning("Frame error: %s", exc)
        return None


async def capture_loop(
    loop: asyncio.AbstractEventLoop, executor: ThreadPoolExecutor
) -> None:
    """
    Async capture loop targeting cfg['capture_fps'] frames per second.
    Offloads the synchronous mss grab to a dedicated single-thread executor.
    """
    fps_window: list[float] = []

    while True:
        t0 = loop.time()
        with _state_lock:
            target_fps = max(1.0, float(_cfg.get("capture_fps", 30)))
        frame_time = 1.0 / target_fps

        result = await loop.run_in_executor(executor, _capture_one_frame)

        if result is not None:
            leds, mode = result
            now = time.monotonic()
            fps_window.append(now)
            fps_window = [t for t in fps_window if now - t < 2.0]
            if len(fps_window) >= 2:
                span = max(0.05, now - fps_window[0])
                fps = (len(fps_window) - 1) / span
            else:
                fps = target_fps

            update_status(fps, len(leds), mode)

            payload = {"leds": [list(c) for c in leds], "fps": round(fps, 1)}
            try:
                broadcast_queue.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    broadcast_queue.get_nowait()
                    broadcast_queue.put_nowait(payload)
                except Exception:
                    pass

        elapsed = loop.time() - t0
        await asyncio.sleep(max(0.0, frame_time - elapsed))


# ---------------------------------------------------------------------------
# App startup / shutdown lifecycle hooks
# ---------------------------------------------------------------------------

async def _startup() -> None:
    """Start the broadcaster and capture tasks when uvicorn is ready."""
    global _executor, _bg_tasks
    loop = asyncio.get_running_loop()
    # Single worker thread guarantees mss always runs on the same Windows GDI thread
    _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture")
    _bg_tasks = [
        asyncio.create_task(broadcaster_task(), name="broadcaster"),
        asyncio.create_task(capture_loop(loop, _executor), name="capture_loop"),
    ]
    logger.info("Ambient Light server running → http://localhost:8000")


async def _shutdown() -> None:
    """Cancel background tasks and release hardware/capture resources."""
    global _executor, _bg_tasks
    for task in _bg_tasks:
        task.cancel()
    if _bg_tasks:
        await asyncio.gather(*_bg_tasks, return_exceptions=True)
    _bg_tasks.clear()

    with _state_lock:
        _close_components()

    if _executor is not None:
        _executor.shutdown(wait=False)
        _executor = None


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main() -> None:
    cfg = load_config()
    _init_components(cfg)
    set_config_change_callback(_on_config_change)
    register_startup_hook(_startup)
    register_shutdown_hook(_shutdown)

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
        reload=False,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
