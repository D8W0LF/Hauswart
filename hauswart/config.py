"""Statische Systemkonfiguration (YAML), wird beim Start einmal geladen."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml


@dataclass
class WebConfig:
    host: str = "0.0.0.0"
    port: int = 8080
    username: str = ""
    password: str = ""


@dataclass
class LedConfig:
    driver: str = "simulator"
    gpio: int = 18
    count: int = 30
    pixel_order: str = "GRB"
    max_brightness: float = 0.6


@dataclass
class HeatpumpConfig:
    enabled: bool = False
    host: str = ""
    port: int = 502
    unit_id: int = 1
    profile: str = "navigator_2"
    poll_interval: float = 30.0
    timeout: float = 5.0
    offline_after_failures: int = 4


@dataclass
class Config:
    data_dir: Path = Path("./data")
    timezone: str = "Europe/Berlin"
    log_level: str = "INFO"
    web: WebConfig = field(default_factory=WebConfig)
    led: LedConfig = field(default_factory=LedConfig)
    heatpump: HeatpumpConfig = field(default_factory=HeatpumpConfig)


def _build(cls, raw: dict[str, Any] | None):
    raw = raw or {}
    known = {f.name for f in fields(cls)}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"Unbekannte Konfigurationsschlüssel in {cls.__name__}: {sorted(unknown)}")
    return cls(**raw)


def load_config(path: str | Path | None) -> Config:
    """Lädt die YAML-Datei; ohne Pfad gelten Defaults (Simulator, WP aus)."""
    raw: dict[str, Any] = {}
    if path:
        with open(path, encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    cfg = Config(
        data_dir=Path(raw.pop("data_dir", "./data")),
        timezone=raw.pop("timezone", "Europe/Berlin"),
        log_level=raw.pop("log_level", "INFO"),
        web=_build(WebConfig, raw.pop("web", None)),
        led=_build(LedConfig, raw.pop("led", None)),
        heatpump=_build(HeatpumpConfig, raw.pop("heatpump", None)),
    )
    if raw:
        raise ValueError(f"Unbekannte Konfigurationsschlüssel: {sorted(raw)}")
    if cfg.heatpump.profile not in ("navigator_2", "navigator_1x"):
        raise ValueError("heatpump.profile muss 'navigator_2' oder 'navigator_1x' sein")
    if cfg.led.driver not in ("neopixel", "pi5", "simulator"):
        raise ValueError("led.driver muss 'neopixel', 'pi5' oder 'simulator' sein")
    return cfg
