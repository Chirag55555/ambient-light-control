"""
tests/test_effects_and_api.py
Unit tests for scene_effects.py, hardware_sender.py, and server/api.py.
"""

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from engine.scene_effects import SceneEffects
from output.hardware_sender import HardwareSender
import server.api as api


def _run_sync(coro):
    """Execute a non-blocking async coroutine without spawning a socketpair loop."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("Coroutine yielded unexpectedly during synchronous unit test")


class TestSceneEffects:
    def test_solid_effect_length_and_clamp(self):
        fx = SceneEffects()
        leds = fx.get_effect("solid", 12, {"solid_color": [300, -5, 120]}, 0.0)
        assert len(leds) == 12
        assert all(c == (255, 0, 120) for c in leds)

    def test_breathing_effect_range(self):
        fx = SceneEffects()
        leds = fx.get_effect(
            "breathing", 8, {"solid_color": [200, 100, 50], "effect_speed": 1.0}, 0.25
        )
        assert len(leds) == 8
        for r, g, b in leds:
            assert 0 <= r <= 200 and 0 <= g <= 100 and 0 <= b <= 50

    def test_rainbow_wave_distinct_hues(self):
        fx = SceneEffects()
        leds = fx.get_effect("rainbow_wave", 10, {"effect_speed": 1.0}, 0.0)
        assert len(leds) == 10
        assert len(set(leds)) > 1

    def test_fire_small_and_normal_counts(self):
        fx = SceneEffects()
        for count in (1, 2, 3, 24):
            leds = fx.get_effect("fire", count, {"effect_speed": 1.0}, 0.0)
            assert len(leds) == count
            for r, g, b in leds:
                assert 0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255


class TestHardwareSender:
    def test_simulator_is_safe_noop(self):
        sender = HardwareSender(target="simulator")
        sender.send([(255, 0, 0), (0, 255, 0)])
        sender.close()

    def test_pack_rgb_clamps_values(self):
        packed = HardwareSender._pack_rgb([(300, -10, 128)])
        assert bytes(packed) == bytes([255, 0, 128])


class TestApiEndpoints:
    def test_get_and_post_config_isolated(self, tmp_path: Path, monkeypatch):
        temp_cfg = tmp_path / "config.json"
        shutil.copy(api.CONFIG_PATH, temp_cfg)
        monkeypatch.setattr(api, "CONFIG_PATH", temp_cfg)

        callback_payloads = []
        monkeypatch.setattr(api, "_on_config_change", lambda cfg: callback_payloads.append(cfg))

        initial = _run_sync(api.get_config())
        assert initial["mode"] == "screen_sync"

        update = api.ConfigUpdate(mode="fire", brightness=0.75)
        updated = _run_sync(api.post_config(update))
        assert updated["mode"] == "fire"
        assert updated["brightness"] == 0.75
        assert len(callback_payloads) == 1

        persisted = json.loads(temp_cfg.read_text(encoding="utf-8"))
        assert persisted["mode"] == "fire"

    def test_invalid_config_rejected(self):
        with pytest.raises(ValidationError):
            api.ConfigUpdate(mode="invalid_mode", led_top=-5)

    def test_status_endpoint(self):
        api.update_status(29.94, 96, "rainbow_wave")
        data = _run_sync(api.get_status())
        assert data == {"fps": 29.9, "led_count": 96, "mode": "rainbow_wave"}
