"""
tests/test_zone_mapper.py
Unit tests for capture/zone_mapper.py
"""

import numpy as np
import pytest

from capture.zone_mapper import ZoneMapper


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def default_mapper() -> ZoneMapper:
    return ZoneMapper(led_top=10, led_bottom=10, led_left=6, led_right=6)


def make_frame(h: int, w: int, r: int, g: int, b: int) -> np.ndarray:
    """Create a solid-colour frame of shape (H, W, 3)."""
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    frame[:, :, 0] = r
    frame[:, :, 1] = g
    frame[:, :, 2] = b
    return frame


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestLedCount:
    def test_total_led_count_matches_config(self, default_mapper):
        """Total LEDs == sum of all four edge counts."""
        assert default_mapper.total_leds == 10 + 10 + 6 + 6

    def test_map_returns_correct_length(self, default_mapper):
        frame = make_frame(100, 180, 128, 64, 32)
        leds = default_mapper.map(frame)
        assert len(leds) == default_mapper.total_leds

    def test_each_edge_count_via_mapping(self, default_mapper):
        """Verify per-edge counts by checking total segments."""
        frame = make_frame(108, 192, 0, 0, 0)
        leds = default_mapper.map(frame)
        # bottom + left + top + right
        expected = 10 + 6 + 10 + 6
        assert len(leds) == expected


class TestPureColourMapping:
    def test_pure_red_frame_all_zones_red(self, default_mapper):
        """A fully red frame should map every LED to approximately (255, 0, 0)."""
        frame = make_frame(100, 180, 255, 0, 0)
        leds = default_mapper.map(frame)
        for i, (r, g, b) in enumerate(leds):
            assert r == 255, f"LED {i}: expected R=255, got {r}"
            assert g == 0,   f"LED {i}: expected G=0, got {g}"
            assert b == 0,   f"LED {i}: expected B=0, got {b}"

    def test_pure_green_frame(self, default_mapper):
        frame = make_frame(100, 180, 0, 255, 0)
        leds = default_mapper.map(frame)
        for r, g, b in leds:
            assert r == 0 and g == 255 and b == 0

    def test_pure_blue_frame(self, default_mapper):
        frame = make_frame(100, 180, 0, 0, 255)
        leds = default_mapper.map(frame)
        for r, g, b in leds:
            assert r == 0 and g == 0 and b == 255

    def test_black_frame_all_zeros(self, default_mapper):
        frame = make_frame(100, 180, 0, 0, 0)
        leds = default_mapper.map(frame)
        for r, g, b in leds:
            assert (r, g, b) == (0, 0, 0)

    def test_white_frame(self, default_mapper):
        frame = make_frame(100, 180, 255, 255, 255)
        leds = default_mapper.map(frame)
        for r, g, b in leds:
            assert r == 255 and g == 255 and b == 255


class TestRgbRange:
    def test_all_values_in_byte_range(self):
        """All returned RGB values must be in [0, 255]."""
        mapper = ZoneMapper(led_top=20, led_bottom=20, led_left=12, led_right=12)
        rng = np.random.default_rng(seed=42)
        frame = rng.integers(0, 256, size=(108, 192, 3), dtype=np.uint8)
        leds = mapper.map(frame)
        for r, g, b in leds:
            assert 0 <= r <= 255
            assert 0 <= g <= 255
            assert 0 <= b <= 255


class TestEdgeCases:
    def test_minimum_one_led_per_edge(self):
        mapper = ZoneMapper(led_top=1, led_bottom=1, led_left=1, led_right=1)
        frame = make_frame(50, 80, 100, 150, 200)
        leds = mapper.map(frame)
        assert len(leds) == 4

    def test_large_led_count(self):
        mapper = ZoneMapper(led_top=100, led_bottom=100, led_left=60, led_right=60)
        frame = make_frame(200, 360, 128, 128, 128)
        leds = mapper.map(frame)
        assert len(leds) == 320
        for r, g, b in leds:
            assert 120 <= r <= 136  # allow rounding

    def test_non_divisible_dimensions(self):
        """Frame width/height not perfectly divisible by LED count — no crash."""
        mapper = ZoneMapper(led_top=7, led_bottom=7, led_left=5, led_right=5)
        frame = make_frame(97, 173, 200, 100, 50)
        leds = mapper.map(frame)
        assert len(leds) == 7 + 7 + 5 + 5

    def test_more_leds_than_pixels_no_nan(self):
        """LED count > frame width/height should not produce empty-slice NaNs."""
        mapper = ZoneMapper(led_top=300, led_bottom=300, led_left=200, led_right=200)
        frame = make_frame(50, 80, 10, 20, 30)
        leds = mapper.map(frame)
        assert len(leds) == 1000
        for r, g, b in leds:
            assert (r, g, b) == (10, 20, 30)

    def test_clockwise_zone_ordering(self):
        """Verify bottom(R->L), left(B->T), top(L->R), right(T->B) ordering."""
        mapper = ZoneMapper(led_top=2, led_bottom=2, led_left=2, led_right=2, strip_depth=0.25)
        # 40x40 frame with distinct quadrants
        frame = np.zeros((40, 40, 3), dtype=np.uint8)
        frame[:20, :20] = [255, 0, 0]     # Top-Left: Red
        frame[:20, 20:] = [0, 255, 0]     # Top-Right: Green
        frame[20:, :20] = [0, 0, 255]     # Bottom-Left: Blue
        frame[20:, 20:] = [255, 255, 0]   # Bottom-Right: Yellow

        leds = mapper.map(frame)
        # bottom(R->L): Yellow, Blue
        assert leds[0] == (255, 255, 0)
        assert leds[1] == (0, 0, 255)
        # left(B->T): Blue, Red
        assert leds[2] == (0, 0, 255)
        assert leds[3] == (255, 0, 0)
        # top(L->R): Red, Green
        assert leds[4] == (255, 0, 0)
        assert leds[5] == (0, 255, 0)
        # right(T->B): Green, Yellow
        assert leds[6] == (0, 255, 0)
        assert leds[7] == (255, 255, 0)
