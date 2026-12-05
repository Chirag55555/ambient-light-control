"""
tests/test_processor.py
Unit tests for engine/color_processor.py
"""

import colorsys
import pytest

from capture.zone_mapper import LEDArray
from engine.color_processor import ColorProcessor


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_leds(n: int, r: int, g: int, b: int) -> LEDArray:
    return [(r, g, b)] * n


def make_gradient_leds(n: int) -> LEDArray:
    """n LEDs with values evenly spread from (0,0,0) to (255,255,255)."""
    return [(int(i / (n - 1) * 255),) * 3 for i in range(n)]


# ---------------------------------------------------------------------------
# Temporal smoothing (lerp)
# ---------------------------------------------------------------------------

class TestLerpSmoothing:
    def test_alpha_one_is_instant(self):
        """With smoothing=1.0 the first frame should instantly equal the input."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=1.0, brightness=1.0)
        target = make_leds(4, 200, 100, 50)
        result = proc.process(target)
        assert result == target

    def test_alpha_zero_is_frozen(self):
        """With smoothing=0 the output should stay at the initial value."""
        proc = ColorProcessor(smoothing=0.0, gamma=1.0, saturation=1.0, brightness=1.0)
        initial = make_leds(4, 50, 50, 50)
        # Seed the previous frame
        proc._prev = initial[:]
        # Apply a very different target
        target = make_leds(4, 200, 200, 200)
        result = proc.process(target)
        # Should remain at initial (alpha=0 → no movement)
        for r, g, b in result:
            assert r == 50 and g == 50 and b == 50

    def test_lerp_converges_over_frames(self):
        """
        Repeatedly processing the same target with alpha=0.5 should converge
        within 20 frames to within 5 units of the target.
        """
        proc = ColorProcessor(smoothing=0.5, gamma=1.0, saturation=1.0, brightness=1.0)
        target = make_leds(1, 200, 100, 50)
        for _ in range(20):
            result = proc.process(target)
        r, g, b = result[0]
        assert abs(r - 200) <= 5
        assert abs(g - 100) <= 5
        assert abs(b -  50) <= 5

    def test_lerp_values_are_between_prev_and_target(self):
        """
        After one step with alpha=0.5, every channel should be exactly halfway.
        """
        proc = ColorProcessor(smoothing=0.5, gamma=1.0, saturation=1.0, brightness=1.0)
        proc._prev = make_leds(1, 0, 0, 0)
        target = make_leds(1, 100, 80, 60)
        result = proc.process(target)
        r, g, b = result[0]
        # 0 + 0.5*(100-0) = 50
        assert abs(r - 50) <= 2
        assert abs(g - 40) <= 2
        assert abs(b - 30) <= 2


# ---------------------------------------------------------------------------
# Gamma correction
# ---------------------------------------------------------------------------

class TestGammaCorrection:
    def test_gamma_one_passthrough(self):
        """gamma=1.0 should leave mid-values unchanged (identity curve)."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=1.0, brightness=1.0)
        leds = make_leds(5, 128, 64, 200)
        result = proc.process(leds)
        for r, g, b in result:
            assert abs(r - 128) <= 2
            assert abs(g -  64) <= 2
            assert abs(b - 200) <= 2

    def test_gamma_brightens_midtones(self):
        """With gamma=2.2 a mid-grey should be brighter than 128."""
        proc = ColorProcessor(smoothing=1.0, gamma=2.2, saturation=1.0, brightness=1.0)
        leds = make_leds(1, 128, 128, 128)
        result = proc.process(leds)
        r, g, b = result[0]
        assert r > 128, "gamma=2.2 should brighten 128/255"

    def test_gamma_endpoints_unchanged(self):
        """Black (0) and white (255) must be preserved under any gamma."""
        proc = ColorProcessor(smoothing=1.0, gamma=2.2, saturation=1.0, brightness=1.0)
        leds = [(0, 0, 0), (255, 255, 255)]
        result = proc.process(leds)
        assert result[0] == (0, 0, 0)
        assert result[1] == (255, 255, 255)


# ---------------------------------------------------------------------------
# Saturation boost
# ---------------------------------------------------------------------------

class TestSaturation:
    def test_saturation_unity_passthrough(self):
        """saturation=1.0 should not change colours."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=1.0, brightness=1.0)
        leds = make_leds(3, 180, 90, 30)
        result = proc.process(leds)
        for r, g, b in result:
            assert abs(r - 180) <= 3
            assert abs(g -  90) <= 3
            assert abs(b -  30) <= 3

    def test_saturation_increases_colorfulness(self):
        """
        Increasing saturation should widen the gap between the highest and
        lowest channel values (more colourful).
        """
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=2.0, brightness=1.0)
        base = make_leds(1, 180, 90, 30)
        result = proc.process(base)
        r, g, b = result[0]
        spread_after  = max(r, g, b) - min(r, g, b)
        spread_before = max(180, 90, 30) - min(180, 90, 30)  # 150
        assert spread_after >= spread_before, "Saturation boost should increase colour spread"

    def test_saturation_on_grey_is_noop(self):
        """Pure grey (R=G=B) has zero saturation; boosting it changes nothing."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=3.0, brightness=1.0)
        leds = make_leds(1, 128, 128, 128)
        result = proc.process(leds)
        r, g, b = result[0]
        assert abs(r - 128) <= 2
        assert abs(g - 128) <= 2
        assert abs(b - 128) <= 2


# ---------------------------------------------------------------------------
# Brightness scaling
# ---------------------------------------------------------------------------

class TestBrightness:
    def test_brightness_clamp_no_overflow(self):
        """Brightness > 1 must never produce values > 255."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=1.0, brightness=5.0)
        leds = make_leds(10, 255, 255, 255)
        result = proc.process(leds)
        for r, g, b in result:
            assert r <= 255 and g <= 255 and b <= 255

    def test_brightness_zero_is_black(self):
        """Brightness=0 should produce black LEDs."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=1.0, brightness=0.0)
        leds = make_leds(4, 200, 150, 100)
        result = proc.process(leds)
        for r, g, b in result:
            assert r == 0 and g == 0 and b == 0

    def test_brightness_half_scales_down(self):
        """Brightness=0.5 should roughly halve the channel values."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=1.0, brightness=0.5)
        leds = make_leds(1, 200, 100, 50)
        result = proc.process(leds)
        r, g, b = result[0]
        assert abs(r - 100) <= 3
        assert abs(g -  50) <= 3
        assert abs(b -  25) <= 3


# ---------------------------------------------------------------------------
# update_params
# ---------------------------------------------------------------------------

class TestUpdateParams:
    def test_update_smoothing_live(self):
        proc = ColorProcessor(smoothing=0.5)
        proc.update_params(smoothing=0.9)
        assert proc.smoothing == pytest.approx(0.9)

    def test_update_multiple_params(self):
        proc = ColorProcessor()
        proc.update_params(gamma=1.5, saturation=2.0, brightness=0.8)
        assert proc.gamma      == pytest.approx(1.5)
        assert proc.saturation == pytest.approx(2.0)
        assert proc.brightness == pytest.approx(0.8)

    def test_reset_clears_history(self):
        proc = ColorProcessor(smoothing=0.5)
        proc._prev = make_leds(5, 100, 100, 100)
        proc.reset()
        assert proc._prev is None

    def test_low_alpha_does_not_stall_on_truncation(self):
        """Low alpha should still converge toward small targets via float state."""
        proc = ColorProcessor(smoothing=0.05, gamma=1.0, saturation=1.0, brightness=1.0)
        proc._prev = make_leds(1, 0, 0, 0)
        target = make_leds(1, 10, 10, 10)
        for _ in range(100):
            result = proc.process(target)
        assert result[0] == (10, 10, 10)

    def test_brightness_zero_does_not_erase_lerp_state(self):
        """Setting brightness=0 temporarily must not corrupt smoothing history."""
        proc = ColorProcessor(smoothing=1.0, gamma=1.0, saturation=1.0, brightness=0.0)
        target = make_leds(1, 180, 90, 45)
        dark = proc.process(target)
        assert dark == [(0, 0, 0)]
        proc.update_params(brightness=1.0)
        lit = proc.process(target)
        assert lit == [(180, 90, 45)]
