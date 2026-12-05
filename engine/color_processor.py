"""
engine/color_processor.py
Applies temporal smoothing (lerp), gamma correction, saturation boost,
and global brightness scaling to raw LED colour arrays.
"""

from __future__ import annotations

import colorsys
from typing import Sequence

import numpy as np

from capture.zone_mapper import LEDArray

_FloatLEDArray = list[tuple[float, float, float]]


class ColorProcessor:
    """
    Post-processes raw per-LED RGB values to produce smooth, corrected output.

    Parameters
    ----------
    smoothing : float
        Lerp alpha per frame (0 = frozen, 1 = instant). Default 0.25.
    gamma : float
        Gamma correction exponent. Values > 1 brighten mid-tones. Default 2.2.
    saturation : float
        Saturation multiplier (1.0 = unchanged). Default 1.3.
    brightness : float
        Global brightness scale (0–1+). Values > 1 are clamped after gamma. Default 1.0.
    """

    def __init__(
        self,
        smoothing: float = 0.25,
        gamma: float = 2.2,
        saturation: float = 1.3,
        brightness: float = 1.0,
    ) -> None:
        self.smoothing = float(smoothing)
        self.gamma = float(gamma)
        self.saturation = float(saturation)
        self.brightness = float(brightness)
        self._prev: _FloatLEDArray | LEDArray | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def process(self, raw: LEDArray) -> LEDArray:
        """
        Run the full processing pipeline on a raw LED array.

        Steps:
            1. Temporal lerp against the previous smoothed state (kept as floats
               to avoid truncation stall and colour-correction feedback loops).
            2. Saturation boost (HSV space).
            3. Global brightness scale.
            4. Gamma correction.

        Parameters
        ----------
        raw : LEDArray
            Incoming (R, G, B) values per LED.

        Returns
        -------
        LEDArray
            Processed (R, G, B) values per LED.
        """
        if not raw:
            return []

        if self._prev is None or len(self._prev) != len(raw):
            self._prev = [(float(r), float(g), float(b)) for r, g, b in raw]

        smoothed = self._lerp(self._prev, raw, self.smoothing)
        self._prev = smoothed

        saturated = self._apply_saturation(smoothed, self.saturation)
        brightened = self._apply_brightness(saturated, self.brightness)
        corrected = self._apply_gamma(brightened, self.gamma)
        return corrected

    def reset(self) -> None:
        """Clear the smoothing history (call when LED count changes)."""
        self._prev = None

    def update_params(
        self,
        smoothing: float | None = None,
        gamma: float | None = None,
        saturation: float | None = None,
        brightness: float | None = None,
    ) -> None:
        """Update processing parameters at runtime (thread-safe for simple assignment)."""
        if smoothing is not None:
            self.smoothing = float(smoothing)
        if gamma is not None:
            self.gamma = float(gamma)
        if saturation is not None:
            self.saturation = float(saturation)
        if brightness is not None:
            self.brightness = float(brightness)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _lerp(
        prev: Sequence[tuple[float, float, float] | tuple[int, int, int]],
        target: LEDArray,
        alpha: float,
    ) -> _FloatLEDArray:
        """
        Linear interpolation between previous and target LED arrays.

            out[i] = prev[i] + alpha * (target[i] - prev[i])

        Returns floating-point triplets so low alpha values converge smoothly
        without getting stuck on integer truncation.
        """
        result: _FloatLEDArray = []
        alpha = max(0.0, min(1.0, alpha))
        for (pr, pg, pb), (tr, tg, tb) in zip(prev, target):
            r = pr + alpha * (tr - pr)
            g = pg + alpha * (tg - pg)
            b = pb + alpha * (tb - pb)
            result.append((r, g, b))
        return result

    @staticmethod
    def _apply_saturation(
        leds: Sequence[tuple[float, float, float] | tuple[int, int, int]],
        factor: float,
    ) -> _FloatLEDArray:
        """
        Boost or reduce saturation by converting to HSV, scaling S, then back to RGB.

        Parameters
        ----------
        factor : float
            Saturation multiplier (1.0 = no change).
        """
        factor = max(0.0, factor)
        result: _FloatLEDArray = []
        for r, g, b in leds:
            h, s, v = colorsys.rgb_to_hsv(
                max(0.0, min(1.0, r / 255.0)),
                max(0.0, min(1.0, g / 255.0)),
                max(0.0, min(1.0, b / 255.0)),
            )
            s = min(1.0, s * factor)
            nr, ng, nb = colorsys.hsv_to_rgb(h, s, v)
            result.append((nr * 255.0, ng * 255.0, nb * 255.0))
        return result

    @staticmethod
    def _apply_brightness(
        leds: Sequence[tuple[float, float, float] | tuple[int, int, int]],
        factor: float,
    ) -> LEDArray:
        """
        Scale all channels by a brightness factor, rounding and clamping to [0, 255].
        """
        factor = max(0.0, factor)
        result: LEDArray = []
        for r, g, b in leds:
            result.append((
                max(0, min(255, int(round(r * factor)))),
                max(0, min(255, int(round(g * factor)))),
                max(0, min(255, int(round(b * factor)))),
            ))
        return result

    @staticmethod
    def _apply_gamma(leds: LEDArray, gamma: float) -> LEDArray:
        """
        Apply gamma correction:  out = (in / 255)^(1/gamma) * 255

        A gamma > 1 brightens mid-tones (corrects for LED non-linearity).
        """
        if gamma <= 0:
            return leds
        inv_gamma = 1.0 / gamma
        lut = np.round(np.power(np.arange(256) / 255.0, inv_gamma) * 255.0).astype(
            np.uint8
        )
        result: LEDArray = []
        for r, g, b in leds:
            result.append((int(lut[r]), int(lut[g]), int(lut[b])))
        return result
