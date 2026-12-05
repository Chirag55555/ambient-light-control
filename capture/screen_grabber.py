"""
capture/screen_grabber.py
Captures the selected monitor using mss and downscales for low CPU usage.
"""

from __future__ import annotations

import numpy as np
import mss
import mss.tools
from typing import Any


class ScreenGrabber:
    """
    Wraps mss to capture a single monitor and optionally downscale the frame.

    Attributes
    ----------
    monitor_index : int
        1-based index of the monitor to capture (1 = primary).
    scale : float
        Downscale factor (0 < scale <= 1). 0.1 = 10% of native resolution.
    """

    def __init__(self, monitor_index: int = 1, scale: float = 0.1) -> None:
        self.monitor_index = monitor_index
        self.scale = max(0.01, min(1.0, scale))
        self._sct = mss.mss()
        self._update_monitor()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def grab(self) -> np.ndarray:
        """
        Capture one frame from the configured monitor.

        Returns
        -------
        np.ndarray
            RGB image array of shape (H, W, 3) dtype uint8, downscaled.
        """
        raw = self._sct.grab(self._monitor)
        # mss returns BGRA; convert to RGB via numpy
        frame = np.frombuffer(raw.raw, dtype=np.uint8).reshape(
            (raw.height, raw.width, 4)
        )
        # Drop alpha, swap B and R → RGB
        rgb = frame[:, :, 2::-1].copy()
        # Downscale using nearest-neighbour stride slicing (no OpenCV needed)
        if self.scale < 1.0:
            rgb = self._downscale(rgb)
        return rgb

    def list_monitors(self) -> list[dict[str, Any]]:
        """
        Return metadata for all detected monitors.

        Returns
        -------
        list[dict]
            Each dict has keys: index, left, top, width, height.
        """
        return [
            {
                "index": i,
                "left": m["left"],
                "top": m["top"],
                "width": m["width"],
                "height": m["height"],
            }
            for i, m in enumerate(self._sct.monitors)
            if i > 0  # index 0 is the virtual all-monitors bounding box
        ]

    def update_monitor(self, monitor_index: int) -> None:
        """Switch capture to a different monitor index."""
        self.monitor_index = monitor_index
        self._update_monitor()

    def close(self) -> None:
        """Release the mss context."""
        self._sct.close()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _update_monitor(self) -> None:
        monitors = self._sct.monitors
        if self.monitor_index < 1 or self.monitor_index >= len(monitors):
            self.monitor_index = 1
        self._monitor = monitors[self.monitor_index]

    def _downscale(self, frame: np.ndarray) -> np.ndarray:
        """
        Nearest-neighbour downscale via numpy index striding.
        Fast and dependency-free for small scale factors.
        """
        h, w = frame.shape[:2]
        new_h = max(1, int(h * self.scale))
        new_w = max(1, int(w * self.scale))
        # Build row/col index arrays
        row_idx = (np.linspace(0, h - 1, new_h)).astype(np.int32)
        col_idx = (np.linspace(0, w - 1, new_w)).astype(np.int32)
        return frame[np.ix_(row_idx, col_idx)]
