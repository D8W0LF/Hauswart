"""Benutzereinstellungen, die über die Weboberfläche geändert werden.

Gespeichert als JSON in <data_dir>/settings.json. Fehlende Schlüssel werden
mit Defaults aufgefüllt, so dass neue Versionen alte Dateien weiterlesen.
"""

from __future__ import annotations

import copy
import re
import threading
from pathlib import Path
from typing import Any

from .storage import read_json, write_json

HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

DEFAULT_SETTINGS: dict[str, Any] = {
    "categories": [
        {"key": "rest", "name": "Restmüll", "color": "#ffffff", "keywords": ["Restmüll", "Restabfall", "Rest"]},
        {"key": "bio", "name": "Biotonne", "color": "#00c800", "keywords": ["Bio"]},
        {"key": "papier", "name": "Papier", "color": "#0040ff", "keywords": ["Papier", "Altpapier", "PPK"]},
        {"key": "gelb", "name": "Gelber Sack", "color": "#ffa000", "keywords": ["Gelb", "Wertstoff", "Verpackung"]},
    ],
    "display": {
        # Leuchten ab <start_days_before> Tage vor der Abholung um <start_time>
        # bis zum Abholtag um <end_time>.
        "start_days_before": 1,
        "start_time": "15:00",
        "end_time": "10:00",
        "brightness": 0.5,
        # segments = Streifen wird in gleich große Abschnitte je Tonne geteilt
        # cycle    = ganzer Streifen wechselt alle 2 s die Farbe
        "layout": "segments",
    },
    "heatpump_alert": {
        "enabled": True,
        "color": "#ff0000",
        # full  = ganzer Streifen dauerhaft in der Alarmfarbe, unabhängig vom
        #         Leuchtzeitraum; ist eine Tonne fällig, sekündlicher Wechsel
        #         Alarmfarbe -> Müllfarbe(n)
        # pixel = nur die letzte LED leuchtet dauerhaft in der Alarmfarbe
        "mode": "full",
        # Auch reine Meldungen (Nachrichtennummer ohne Summenstörung) anzeigen
        "alert_on_message": False,
        # Verbindungsverlust zur Wärmepumpe an der letzten LED anzeigen
        "show_offline": True,
        "offline_color": "#ff00ff",
    },
    "calendar": {
        # Optional: ICS-Adresse des Entsorgers, wird regelmäßig abgerufen.
        "url": "",
        "refresh_hours": 12,
    },
}


class SettingsError(ValueError):
    pass


def _merge(defaults: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(defaults)
    for key, value in (data or {}).items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def validate(s: dict[str, Any]) -> dict[str, Any]:
    cats = s.get("categories")
    if not isinstance(cats, list) or not cats:
        raise SettingsError("Mindestens eine Müllart ist nötig.")
    seen: set[str] = set()
    for c in cats:
        key = str(c.get("key", "")).strip()
        if not re.fullmatch(r"[a-z0-9_-]{1,32}", key):
            raise SettingsError(f"Ungültiger Schlüssel für Müllart: {key!r}")
        if key in seen:
            raise SettingsError(f"Schlüssel doppelt vergeben: {key}")
        seen.add(key)
        if not str(c.get("name", "")).strip():
            raise SettingsError(f"Name fehlt für Müllart {key}")
        if not HEX_COLOR.match(str(c.get("color", ""))):
            raise SettingsError(f"Ungültige Farbe für {c.get('name')}: {c.get('color')}")
        kws = c.get("keywords")
        if not isinstance(kws, list) or not [k for k in kws if str(k).strip()]:
            raise SettingsError(f"Mindestens ein Suchbegriff für {c.get('name')} nötig.")
        c["keywords"] = [str(k).strip() for k in kws if str(k).strip()]

    d = s["display"]
    if not HHMM.match(d["start_time"]) or not HHMM.match(d["end_time"]):
        raise SettingsError("Zeiten bitte als HH:MM angeben.")
    d["start_days_before"] = int(d["start_days_before"])
    if not 0 <= d["start_days_before"] <= 7:
        raise SettingsError("Vorlauf muss zwischen 0 und 7 Tagen liegen.")
    d["brightness"] = float(d["brightness"])
    if not 0.0 <= d["brightness"] <= 1.0:
        raise SettingsError("Helligkeit muss zwischen 0 und 1 liegen.")
    if d["layout"] not in ("segments", "cycle"):
        raise SettingsError("Unbekannte Darstellung.")

    h = s["heatpump_alert"]
    for key in ("color", "offline_color"):
        if not HEX_COLOR.match(str(h[key])):
            raise SettingsError(f"Ungültige Farbe: {h[key]}")
    if h["mode"] == "blink":  # Name aus Version 0.1-Entwurf
        h["mode"] = "full"
    if h["mode"] not in ("full", "pixel"):
        raise SettingsError("Unbekannter Alarmmodus.")
    for key in ("enabled", "alert_on_message", "show_offline"):
        h[key] = bool(h[key])

    cal = s["calendar"]
    cal["url"] = str(cal.get("url") or "").strip()
    if cal["url"] and not re.match(r"^(https?|webcal)://", cal["url"]):
        raise SettingsError("Kalender-Adresse muss mit http(s):// oder webcal:// beginnen.")
    cal["refresh_hours"] = max(1, int(cal["refresh_hours"]))
    return s


class SettingsStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._data = validate(_merge(DEFAULT_SETTINGS, read_json(path, {})))

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, new: dict[str, Any]) -> dict[str, Any]:
        data = validate(_merge(DEFAULT_SETTINGS, new))
        with self._lock:
            self._data = data
            write_json(self.path, data)
            return copy.deepcopy(data)
