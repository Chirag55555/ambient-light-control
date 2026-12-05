"""
engine/scene_effects.py
Implements preset lighting modes: solid, breathing, rainbow_wave, fire.
All effects except stateful fire are pure functions keyed on time t (seconds).
"""

from __future__ import annotations

import colorsys
import math

import numpy as np

from capture.zone_mapper import LEDArray

# ---------------------------------------------------------------------------
# Fire simulation state (module-level heat buffer, re-initialised on size change)
# ---------------------------------------------------------------------------
_fire_heat: np.ndarray = np.array([], dtype=np.float32)


class SceneEffects:
    """
    Factory class for all non-screen-sync lighting modes.

    Usage::

        effects = SceneEffects()
        leds = effects.get_effect(mode="rainbow_wave", n_leds=96, cfg=config, t=time.monotonic())
    """

    # ------------------------------------------------------------------
    # Public dispatcher
    # ------------------------------------------------------------------

    def get_effect(
        self, mode: str, n_leds: int, cfg: dict, t: float
    ) -> LEDArray:
        """
        Dispatch to the correct effect generator.

        Parameters
        ----------
        mode : str
            One of: 'solid', 'breathing', 'rainbow_wave', 'fire'.
        n_leds : int
            Total number of LEDs.
        cfg : dict
            Full config dict (reads solid_color, effect_speed).
        t : float
            Monotonic time in seconds.

        Returns
        -------
        LEDArray
            List of (R, G, B) tuples, length == n_leds.
        """
        n_leds = max(0, int(n_leds))
        if n_leds == 0:
            return []

        speed: float = float(cfg.get("effect_speed", 1.0))
        raw_color = cfg.get("solid_color", [255, 100, 20])
        if not isinstance(raw_color, (list, tuple)) or len(raw_color) < 3:
            raw_color = [255, 100, 20]
        color: tuple[int, int, int] = (
            int(raw_color[0]),
            int(raw_color[1]),
            int(raw_color[2]),
        )

        if mode == "solid":
            return self.solid(n_leds, color)
        elif mode == "breathing":
            return self.breathing(n_leds, color, speed, t)
        elif mode == "rainbow_wave":
            return self.rainbow_wave(n_leds, speed, t)
        elif mode == "fire":
            return self.fire(n_leds, speed, t)
        else:
            # Fallback: white
            return [(255, 255, 255)] * n_leds

    # ------------------------------------------------------------------
    # Individual effect generators
    # ------------------------------------------------------------------

    @staticmethod
    def solid(n_leds: int, color: tuple[int, int, int]) -> LEDArray:
        """
        Fill all LEDs with a single colour.

        Parameters
        ----------
        n_leds : int
            Number of LEDs.
        color : tuple[int, int, int]
            (R, G, B) values.
        """
        if n_leds <= 0:
            return []
        r, g, b = (int(color[0]), int(color[1]), int(color[2]))
        r, g, b = max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b))
        return [(r, g, b)] * n_leds

    @staticmethod
    def breathing(
        n_leds: int,
        color: tuple[int, int, int],
        speed: float,
        t: float,
    ) -> LEDArray:
        """
        Sine-wave breathing effect — all LEDs pulse together.

        Parameters
        ----------
        speed : float
            Cycles per second.
        t : float
            Current time in seconds.
        """
        if n_leds <= 0:
            return []
        # Sine wave: 0 → 1 → 0 smoothly
        brightness = (math.sin(2 * math.pi * speed * t) + 1) / 2
        r, g, b = (int(color[0]), int(color[1]), int(color[2]))
        cr = max(0, min(255, int(round(r * brightness))))
        cg = max(0, min(255, int(round(g * brightness))))
        cb = max(0, min(255, int(round(b * brightness))))
        return [(cr, cg, cb)] * n_leds

    @staticmethod
    def rainbow_wave(n_leds: int, speed: float, t: float) -> LEDArray:
        """
        A rolling rainbow that travels around the LED strip.

        Each LED has a phase offset proportional to its position;
        time advances the global hue offset.

        Parameters
        ----------
        speed : float
            Full hue rotations per second.
        t : float
            Current time in seconds.
        """
        if n_leds <= 0:
            return []
        result: LEDArray = []
        hue_offset = (speed * t) % 1.0
        for i in range(n_leds):
            hue = (hue_offset + i / n_leds) % 1.0
            r, g, b = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
            result.append((int(r * 255), int(g * 255), int(b * 255)))
        return result

    @staticmethod
    def fire(n_leds: int, speed: float, t: float) -> LEDArray:
        """
        1-D fire simulation using a heat diffusion cellular automaton.

        Heat values propagate upward with cooling, producing a flickering
        flame palette (black → red → orange → yellow → white).

        Parameters
        ----------
        speed : float
            Controls cooling rate (higher = faster/shorter flames).
        t : float
            Unused; fire is stateful and self-advancing.
        """
        global _fire_heat

        if n_leds <= 0:
            return []

        # Re-initialise buffer when LED count changes
        if len(_fire_heat) != n_leds:
            _fire_heat = np.zeros(n_leds, dtype=np.float32)

        # --- Step 1: Cool down every cell slightly ---
        cooling = max(0.01, 0.08 * speed)
        _fire_heat -= np.random.uniform(0, cooling, n_leds).astype(np.float32)
        _fire_heat = np.clip(_fire_heat, 0.0, 1.0)

        # --- Step 2: Diffuse heat upward (index 0 = bottom of fire) ---
        if n_leds >= 3:
            _fire_heat[1:-1] = (
                _fire_heat[:-2] * 0.3
                + _fire_heat[1:-1] * 0.5
                + _fire_heat[2:] * 0.2
            )

        # --- Step 3: Randomly ignite the base ---
        ignite_count = max(1, n_leds // 8)
        ignite_indices = np.random.randint(
            0, min(ignite_count, n_leds), size=ignite_count
        )
        _fire_heat[ignite_indices] = np.random.uniform(
            0.7, 1.0, ignite_count
        ).astype(np.float32)

        # --- Step 4: Map heat → RGB using the fire palette ---
        return [_heat_to_rgb(float(heat)) for heat in _fire_heat]


# ---------------------------------------------------------------------------
# Helper: fire palette mapping
# ---------------------------------------------------------------------------

def _heat_to_rgb(heat: float) -> tuple[int, int, int]:
    """
    Map a heat value [0, 1] to a fire colour.

    Palette:
        0.0 → black
        0.3 → dark red
        0.6 → orange
        0.8 → yellow
        1.0 → white
    """
    heat = max(0.0, min(1.0, heat))
    if heat < 0.3:
        t = heat / 0.3
        return (int(255 * t), 0, 0)
    elif heat < 0.6:
        t = (heat - 0.3) / 0.3
        return (255, int(165 * t), 0)
    elif heat < 0.8:
        t = (heat - 0.6) / 0.2
        return (255, int(165 + 90 * t), 0)
    else:
        t = (heat - 0.8) / 0.2
        return (255, 255, int(255 * t))
