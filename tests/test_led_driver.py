import sys
import types

import pytest

from hauswart.config import LedConfig
from hauswart.led import SimulatorDriver, Ws281xDriver, create_driver


class FakeStrip:
    def __init__(self, num, pin, **kw):
        self.num, self.pin, self.kw = num, pin, kw
        self.pixels = [0] * num
        self.shown = 0

    def begin(self):
        pass

    def setPixelColor(self, i, color):
        self.pixels[i] = color

    def show(self):
        self.shown += 1


@pytest.fixture
def fake_ws281x(monkeypatch):
    mod = types.ModuleType("rpi_ws281x")
    mod.PixelStrip = FakeStrip
    mod.ws = types.SimpleNamespace(WS2811_STRIP_GRB=0x00081000, WS2811_STRIP_RGB=0x00100800)
    monkeypatch.setitem(sys.modules, "rpi_ws281x", mod)
    return mod


def test_ws281x_driver_writes_scaled_colors(fake_ws281x):
    drv = Ws281xDriver(LedConfig(driver="neopixel", gpio=18, count=3, max_brightness=0.5))
    drv.show([(255, 0, 0), (0, 255, 0), (0, 0, 0)], brightness=1.0)
    assert drv._strip.kw["channel"] == 0 and drv._strip.kw["strip_type"] == 0x00081000
    assert drv._strip.pixels == [128 << 16, 128 << 8, 0]


def test_ws281x_rejects_unsupported_gpio(fake_ws281x):
    with pytest.raises(ValueError):
        Ws281xDriver(LedConfig(driver="neopixel", gpio=4, count=3))


def test_falls_back_to_simulator_without_hardware(monkeypatch):
    monkeypatch.setitem(sys.modules, "rpi_ws281x", None)  # Import schlägt fehl
    assert isinstance(create_driver(LedConfig(driver="neopixel")), SimulatorDriver)


def test_ws281x_gpio13_uses_pwm_channel_1(fake_ws281x):
    drv = Ws281xDriver(LedConfig(driver="neopixel", gpio=13, count=3))
    assert drv._strip.pin == 13 and drv._strip.kw["channel"] == 1


def test_ws281x_gpio12_uses_pwm_channel_0(fake_ws281x):
    drv = Ws281xDriver(LedConfig(driver="neopixel", gpio=12, count=3))
    assert drv._strip.pin == 12 and drv._strip.kw["channel"] == 0
