"""Zentrale Steuerung: verbindet Kalender, Wärmepumpe und LED-Streifen."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from zoneinfo import ZoneInfo

from .config import Config
from .heatpump import HeatpumpMonitor
from .led import RGB, create_driver, hex_to_rgb, render
from .settings import SettingsStore
from .waste import CalendarStore, active_categories

log = logging.getLogger(__name__)

FRAME_INTERVAL = 0.2  # Sekunden


class Controller:
    def __init__(self, cfg: Config, heatpump: HeatpumpMonitor | None = None, driver=None):
        self.cfg = cfg
        self.tz = ZoneInfo(cfg.timezone)
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings = SettingsStore(cfg.data_dir / "settings.json")
        self.calendar = CalendarStore(cfg.data_dir, self.tz, lambda: self.settings.get()["categories"])
        self.heatpump = heatpump or HeatpumpMonitor(cfg.heatpump, cfg.data_dir / "state.json", self.now)
        self.driver = driver or create_driver(cfg.led)
        self._preview: tuple[list[RGB], float] | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def now(self) -> dt.datetime:
        return dt.datetime.now(self.tz)

    # -- Zustand -------------------------------------------------------------
    def current_waste(self, now: dt.datetime | None = None) -> tuple[list[str], list[dt.date]]:
        s = self.settings.get()
        keys, days = active_categories(
            self.calendar.pickups(), now or self.now(), s["display"], self.calendar.dismissed()
        )
        # Reihenfolge am Streifen = Reihenfolge der Müllarten in den Einstellungen
        order = {c["key"]: i for i, c in enumerate(s["categories"])}
        return sorted(keys, key=lambda k: order.get(k, len(order))), days

    def dismiss_current(self) -> list[dt.date]:
        _, days = self.current_waste()
        self.calendar.dismiss(days)
        return days

    def preview(self, colors: list[RGB], seconds: float = 10.0) -> None:
        """Zeigt Farben für kurze Zeit an (Farbtest aus den Einstellungen)."""
        self._preview = (colors, time.monotonic() + seconds)

    def frame(self, now: dt.datetime, t: float) -> tuple[list[RGB], float]:
        s = self.settings.get()
        display, alert_cfg = s["display"], s["heatpump_alert"]
        colors_by_key = {c["key"]: hex_to_rgb(c["color"]) for c in s["categories"]}

        if self._preview and time.monotonic() < self._preview[1]:
            waste_colors = self._preview[0]
        else:
            self._preview = None
            keys, _ = self.current_waste(now)
            waste_colors = [colors_by_key[k] for k in keys if k in colors_by_key]

        alert = status_pixel = None
        hp = self.heatpump.snapshot()
        if hp.enabled and alert_cfg["enabled"]:
            if hp.fault or (alert_cfg["alert_on_message"] and hp.message):
                alert = hex_to_rgb(alert_cfg["color"])
            elif not hp.reachable and alert_cfg["show_offline"]:
                status_pixel = hex_to_rgb(alert_cfg["offline_color"])

        frame = render(
            self.cfg.led.count, t, waste_colors, display["layout"],
            alert=alert, alert_mode=alert_cfg["mode"], status_pixel=status_pixel,
        )
        return frame, display["brightness"]

    # -- Threads ---------------------------------------------------------------
    def start(self) -> None:
        self.heatpump.start()
        for target, name in ((self._led_loop, "led"), (self._calendar_loop, "calendar")):
            th = threading.Thread(target=target, name=name, daemon=True)
            th.start()
            self._threads.append(th)

    def _led_loop(self) -> None:
        last: tuple[list[RGB], float] | None = None
        while not self._stop.is_set():
            try:
                current = self.frame(self.now(), time.monotonic())
                if current != last:
                    self.driver.show(*current)
                    last = current
            except Exception:
                log.exception("Fehler beim Aktualisieren der LEDs")
            self._stop.wait(FRAME_INTERVAL)

    def _calendar_loop(self) -> None:
        last_fetch = 0.0
        parsed_on = self.now().date()
        while not self._stop.is_set():
            if self.now().date() != parsed_on:
                # Zeitfenster der aufgelösten Wiederholungen täglich mitschieben
                parsed_on = self.now().date()
                try:
                    self.calendar.refresh_categories()
                except Exception:
                    log.exception("Kalender konnte nicht neu eingelesen werden")
            cal = self.settings.get()["calendar"]
            if cal["url"] and time.monotonic() - last_fetch >= cal["refresh_hours"] * 3600:
                last_fetch = time.monotonic()
                try:
                    self.calendar.fetch_url(cal["url"])
                except Exception:
                    pass  # bereits geloggt; alter Kalender bleibt aktiv
            self._stop.wait(60)

    def stop(self) -> None:
        self._stop.set()
        self.heatpump.stop()
        for th in self._threads:
            th.join(timeout=2)
        self.driver.close()
