"""
capture/zone_mapper.py
Divides top/bottom/left/right screen borders into configurable LED zones
and computes the average RGB per zone.
"""

from __future__ import annotations

import numpy as np

# Type alias: a list of (R, G, B) integer tuples
LEDArray = list[tuple[int, int, int]]


class ZoneMapper:
    """
    Maps a downscaled RGB frame to a list of per-LED average colours.

    LED ordering (clockwise starting bottom-right moving left, matching WLED):
        - bottom : right → left   (index 0 … led_bottom-1)
        - left   : bottom → top   (index led_bottom … led_bottom+led_left-1)
        - top    : left → right
        - right  : top → bottom

    Parameters
    ----------
    led_top, led_bottom, led_left, led_right : int
        Number of LEDs on each edge.
    strip_depth : float
        Fraction of frame height/width to sample per edge (default 15%).
    """

    def __init__(
        self,
        led_top: int = 30,
        led_bottom: int = 30,
        led_left: int = 18,
        led_right: int = 18,
        strip_depth: float = 0.15,
    ) -> None:
        self.led_top = max(1, int(led_top))
        self.led_bottom = max(1, int(led_bottom))
        self.led_left = max(1, int(led_left))
        self.led_right = max(1, int(led_right))
        self.strip_depth = max(0.05, min(0.5, float(strip_depth)))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def total_leds(self) -> int:
        """Total number of LEDs across all four edges."""
        return self.led_top + self.led_bottom + self.led_left + self.led_right

    def map(self, frame: np.ndarray) -> LEDArray:
        """
        Compute average RGB for every LED zone from a downscaled frame.

        Parameters
        ----------
        frame : np.ndarray
            RGB image of shape (H, W, 3), dtype uint8.

        Returns
        -------
        LEDArray
            Flat list of (R, G, B) tuples, length == total_leds.
            Order: bottom(R→L) → left(B→T) → top(L→R) → right(T→B)
        """
        if frame.ndim != 3 or frame.shape[0] == 0 or frame.shape[1] == 0:
            return [(0, 0, 0)] * self.total_leds

        h, w = frame.shape[:2]
        depth_v = max(1, int(h * self.strip_depth))  # vertical strip depth (px)
        depth_h = max(1, int(w * self.strip_depth))  # horizontal strip depth (px)

        # --- Extract edge strips ---
        top_strip    = frame[:depth_v, :, :]                 # (depth_v, W, 3)
        bottom_strip = frame[h - depth_v:, :, :]             # (depth_v, W, 3)
        left_strip   = frame[:, :depth_h, :]                 # (H, depth_h, 3)
        right_strip  = frame[:, w - depth_h:, :]             # (H, depth_h, 3)

        # --- Slice each strip into N zones and average ---
        bottom_leds = self._horizontal_zones(bottom_strip, self.led_bottom, reverse=True)
        left_leds   = self._vertical_zones(left_strip,   self.led_left,   reverse=True)
        top_leds    = self._horizontal_zones(top_strip,   self.led_top,    reverse=False)
        right_leds  = self._vertical_zones(right_strip,  self.led_right,  reverse=False)

        return bottom_leds + left_leds + top_leds + right_leds

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _avg_zone(pixels: np.ndarray) -> tuple[int, int, int]:
        """
        Compute the mean RGB of an arbitrary pixel block.

        Parameters
        ----------
        pixels : np.ndarray
            Shape (H, W, 3) or (N, 3), dtype uint8.

        Returns
        -------
        tuple[int, int, int]
            Averaged (R, G, B) values, each clamped to [0, 255].
        """
        if pixels.size == 0:
            return (0, 0, 0)
        flat = pixels.reshape(-1, 3).astype(np.float32)
        mean = flat.mean(axis=0)
        r, g, b = int(round(float(mean[0]))), int(round(float(mean[1]))), int(round(float(mean[2])))
        return (
            max(0, min(255, r)),
            max(0, min(255, g)),
            max(0, min(255, b)),
        )

    @classmethod
    def _horizontal_zones(
        cls, strip: np.ndarray, n: int, reverse: bool = False
    ) -> LEDArray:
        """
        Divide a horizontal strip (H_strip, W, 3) into n column zones.
        reverse=True → right-to-left ordering.
        """
        _, w, _ = strip.shape
        if w == 0:
            return [(0, 0, 0)] * n
        edges = np.linspace(0, w, n + 1, dtype=np.int32)
        zones: LEDArray = []
        for i in range(n):
            col_start = int(edges[i])
            col_end = int(edges[i + 1])
            # Guard against empty slices when n > w
            if col_end <= col_start:
                col_start = min(col_start, w - 1)
                col_end = col_start + 1
            zone_pixels = strip[:, col_start:col_end, :]
            zones.append(cls._avg_zone(zone_pixels))
        if reverse:
            zones.reverse()
        return zones

    @classmethod
    def _vertical_zones(
        cls, strip: np.ndarray, n: int, reverse: bool = False
    ) -> LEDArray:
        """
        Divide a vertical strip (H, W_strip, 3) into n row zones.
        reverse=True → bottom-to-top ordering.
        """
        h, _, _ = strip.shape
        if h == 0:
            return [(0, 0, 0)] * n
        edges = np.linspace(0, h, n + 1, dtype=np.int32)
        zones: LEDArray = []
        for i in range(n):
            row_start = int(edges[i])
            row_end = int(edges[i + 1])
            # Guard against empty slices when n > h
            if row_end <= row_start:
                row_start = min(row_start, h - 1)
                row_end = row_start + 1
            zone_pixels = strip[row_start:row_end, :, :]
            zones.append(cls._avg_zone(zone_pixels))
        if reverse:
            zones.reverse()
        return zones
