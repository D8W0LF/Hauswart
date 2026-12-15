"""LED-Streifen: Treiber für die Hardware und Berechnung des Anzeigebildes."""

from __future__ import annotations

import logging
from typing import Any, Sequence

from .config import LedConfig

log = logging.getLogger(__name__)

RGB = tuple[int, int, int]
OFF: RGB = (0, 0, 0)

ALERT_PERIOD = 1.0  # Sekunden pro Farbe im Wechsel Störung/Müll
CYCLE_PERIOD = 2.0  # Sekunden pro Farbe im Modus "cycle"


def hex_to_rgb(value: str) -> RGB:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def scale(color: RGB, factor: float) -> RGB:
    factor = max(0.0, min(1.0, factor))
    return tuple(round(c * factor) for c in color)  # type: ignore[return-value]


def render(
    count: int,
    t: float,
    waste_colors: Sequence[RGB],
    layout: str = "segments",
    alert: RGB | None = None,
    alert_mode: str = "full",
    status_pixel: RGB | None = None,
) -> list[RGB]:
    """Berechnet ein Bild für ``count`` LEDs zum Zeitpunkt ``t`` (Sekunden).

    * ``waste_colors``: Farben der heute anstehenden Tonnen
    * ``alert``: Farbe bei Wärmepumpen-Störung (None = keine Störung).
      Modus ``full``: ohne fällige Tonne leuchtet der ganze Streifen dauerhaft
      in der Alarmfarbe; ist eine Tonne fällig, wechselt der ganze Streifen jede
      Sekunde reihum: Alarmfarbe, Tonne 1, Tonne 2, …
      Modus ``pixel``: nur die letzte LED zeigt die Alarmfarbe.
    * ``status_pixel``: Farbe für die letzte LED (z. B. Wärmepumpe offline)
    """
    frame: list[RGB] = [OFF] * count
    if count <= 0:
        return frame

    if waste_colors:
        if layout == "cycle":
            idx = int(t // CYCLE_PERIOD) % len(waste_colors)
            frame = [waste_colors[idx]] * count
        else:
            n = len(waste_colors)
            for i in range(count):
                frame[i] = waste_colors[min(i * n // count, n - 1)]

    if alert is not None:
        if alert_mode == "full":
            sequence = [alert, *waste_colors]
            frame = [sequence[int(t // ALERT_PERIOD) % len(sequence)]] * count
        else:
            status_pixel = alert

    if status_pixel is not None:
        frame[-1] = status_pixel
    return frame


class LedDriver:
    """Basisklasse; merkt sich das letzte Bild für die Vorschau im Web."""

    def __init__(self, cfg: LedConfig):
        self.cfg = cfg
        self.last_frame: list[RGB] = [OFF] * cfg.count

    def show(self, frame: list[RGB], brightness: float) -> None:
        self.last_frame = list(frame)
        self._write([scale(c, brightness * self.cfg.max_brightness) for c in frame])

    def _write(self, frame: list[RGB]) -> None:  # pragma: no cover - Hardware
        raise NotImplementedError

    def close(self) -> None:
        try:
            self._write([OFF] * self.cfg.count)
        except Exception:
            log.debug("LEDs konnten beim Beenden nicht ausgeschaltet werden", exc_info=True)


class SimulatorDriver(LedDriver):
    def __init__(self, cfg: LedConfig):
        super().__init__(cfg)
        self._last_logged: Any = None

    def _write(self, frame: list[RGB]) -> None:
        summary = sorted(set(frame))
        if summary != self._last_logged:
            self._last_logged = summary
            log.debug("LED-Simulator: %s", summary)


# GPIO -> PWM/PCM/SPI-Kanal für rpi_ws281x
WS281X_CHANNELS = {12: 0, 18: 0, 10: 0, 21: 0, 13: 1, 19: 1}


class Ws281xDriver(LedDriver):
    """Raspberry Pi 1-4 / Zero: rpi_ws281x direkt (ohne Adafruit Blinka).

    Benötigt root. Bei PWM-Pins (GPIO12/13/18/19) muss der analoge Audioausgang abgeschaltet
    sein (``dtparam=audio=off``), das erledigt scripts/install.sh.
    """

    def __init__(self, cfg: LedConfig):
        super().__init__(cfg)
        from rpi_ws281x import PixelStrip, ws

        if cfg.gpio not in WS281X_CHANNELS:
            raise ValueError(f"GPIO{cfg.gpio} wird von rpi_ws281x nicht unterstützt (18, 12, 13, 19, 10, 21)")
        order = cfg.pixel_order.upper()
        strip_type = getattr(ws, f"WS2811_STRIP_{order}", None) if len(order) == 3 else getattr(ws, f"SK6812_STRIP_{order}", None)
        if strip_type is None:
            raise ValueError(f"Unbekannte Farbreihenfolge: {cfg.pixel_order}")
        self._strip = PixelStrip(
            cfg.count, cfg.gpio, freq_hz=800_000, dma=10, invert=False,
            brightness=255, channel=WS281X_CHANNELS[cfg.gpio], strip_type=strip_type,
        )
        self._strip.begin()

    def _write(self, frame: list[RGB]) -> None:
        for i, (r, g, b) in enumerate(frame):
            self._strip.setPixelColor(i, (r << 16) | (g << 8) | b)
        self._strip.show()


class Pi5Driver(LedDriver):  # pragma: no cover - benötigt Hardware
    """Raspberry Pi 5: Adafruit CircuitPython NeoPixel mit dem PIO-Treiber
    ``Adafruit-Blinka-Raspberry-Pi5-Neopixel``."""

    def __init__(self, cfg: LedConfig):
        super().__init__(cfg)
        import board
        import neopixel

        pin = getattr(board, f"D{cfg.gpio}")
        order = getattr(neopixel, cfg.pixel_order.upper())
        self._rgbw = len(cfg.pixel_order) == 4
        self._pixels = neopixel.NeoPixel(
            pin, cfg.count, brightness=1.0, auto_write=False, pixel_order=order
        )

    def _write(self, frame: list[RGB]) -> None:
        for i, c in enumerate(frame):
            self._pixels[i] = (*c, 0) if self._rgbw else c
        self._pixels.show()


def create_driver(cfg: LedConfig) -> LedDriver:
    if cfg.driver == "simulator":
        return SimulatorDriver(cfg)
    try:
        return Pi5Driver(cfg) if cfg.driver == "pi5" else Ws281xDriver(cfg)
    except Exception:
        log.exception("NeoPixel-Treiber konnte nicht gestartet werden – nutze Simulator")
        return SimulatorDriver(cfg)
