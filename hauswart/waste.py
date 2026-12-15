"""Müllkalender: ICS einlesen, Termine Müllarten zuordnen, aktive Anzeige berechnen."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events

from .storage import read_json, update_json, write_bytes, write_json

log = logging.getLogger(__name__)

# Wie weit in Vergangenheit/Zukunft Termine (inkl. Wiederholungen) aufgelöst werden
PAST_DAYS = 14
FUTURE_DAYS = 400


@dataclass(frozen=True)
class Pickup:
    date: dt.date
    summary: str
    categories: tuple[str, ...]  # leere Tupel = keiner Müllart zugeordnet


def match_categories(summary: str, categories: list[dict[str, Any]]) -> tuple[str, ...]:
    text = summary.casefold()
    return tuple(
        c["key"] for c in categories
        if any(kw.casefold() in text for kw in c["keywords"])
    )


def parse_ics(
    data: bytes,
    categories: list[dict[str, Any]],
    today: dt.date,
    past_days: int = PAST_DAYS,
    future_days: int = FUTURE_DAYS,
) -> list[Pickup]:
    """Liest eine ICS-Datei und liefert alle Abholtermine im Zeitfenster.

    Ganztagstermine sind der Normalfall bei Entsorgern; Termine mit Uhrzeit
    werden auf ihr Datum reduziert.
    """
    cal = icalendar.Calendar.from_ical(data)
    start = today - dt.timedelta(days=past_days)
    end = today + dt.timedelta(days=future_days)
    pickups: set[Pickup] = set()
    for ev in recurring_ical_events.of(cal).between(start, end):
        dtstart = ev.get("DTSTART")
        if dtstart is None:
            continue
        value = dtstart.dt
        day = value.date() if isinstance(value, dt.datetime) else value
        summary = str(ev.get("SUMMARY", "")).strip()
        pickups.add(Pickup(day, summary, match_categories(summary, categories)))
    return sorted(pickups, key=lambda p: (p.date, p.summary))


def display_window(day: dt.date, display: dict[str, Any], tz: ZoneInfo) -> tuple[dt.datetime, dt.datetime]:
    sh, sm = map(int, display["start_time"].split(":"))
    eh, em = map(int, display["end_time"].split(":"))
    start_day = day - dt.timedelta(days=int(display["start_days_before"]))
    start = dt.datetime.combine(start_day, dt.time(sh, sm), tz)
    end = dt.datetime.combine(day, dt.time(eh, em), tz)
    return start, end


def active_categories(
    pickups: Iterable[Pickup],
    now: dt.datetime,
    display: dict[str, Any],
    dismissed: Iterable[str] = (),
) -> tuple[list[str], list[dt.date]]:
    """Welche Müllarten sollen jetzt leuchten?

    Liefert (Kategorien in Reihenfolge des Auftretens, betroffene Abholtage).
    ``dismissed`` enthält ISO-Daten, die per „Ist draußen“ quittiert wurden.
    """
    tz = now.tzinfo
    dismissed = set(dismissed)
    keys: list[str] = []
    days: list[dt.date] = []
    for p in pickups:
        if not p.categories or p.date.isoformat() in dismissed:
            continue
        start, end = display_window(p.date, display, tz)
        if start <= now < end:
            for k in p.categories:
                if k not in keys:
                    keys.append(k)
            if p.date not in days:
                days.append(p.date)
    return keys, days


@dataclass
class CalendarInfo:
    source: str = ""          # "upload" oder URL
    loaded_at: str = ""       # ISO-Zeitpunkt des letzten erfolgreichen Ladens
    last_error: str = ""
    event_count: int = 0
    unmatched: list[str] = field(default_factory=list)


class CalendarStore:
    """Hält die aktuelle Kalenderdatei und die daraus berechneten Abholtermine."""

    def __init__(self, data_dir: Path, tz: ZoneInfo, categories_fn):
        self.ics_path = data_dir / "calendar.ics"
        self.meta_path = data_dir / "calendar.json"
        self.state_path = data_dir / "state.json"
        self.tz = tz
        self._categories_fn = categories_fn
        self._lock = threading.Lock()
        self._pickups: list[Pickup] = []
        self.info = CalendarInfo(**read_json(self.meta_path, {}))
        self._dismissed: list[str] = read_json(self.state_path, {}).get("dismissed", [])
        if self.ics_path.exists():
            try:
                self._reparse(self.ics_path.read_bytes())
            except Exception as exc:  # beschädigte Datei soll den Start nicht verhindern
                log.exception("Gespeicherter Kalender konnte nicht gelesen werden")
                self.info.last_error = f"Gespeicherter Kalender unlesbar: {exc}"

    # -- Laden -----------------------------------------------------------
    def _today(self) -> dt.date:
        return dt.datetime.now(self.tz).date()

    def _reparse(self, data: bytes, require_events: bool = False) -> list[Pickup]:
        pickups = parse_ics(data, self._categories_fn(), self._today())
        if require_events and not pickups:
            raise ValueError("Die Datei enthält keine Termine im relevanten Zeitraum.")
        with self._lock:
            self._pickups = pickups
        self.info.event_count = len(pickups)
        self.info.unmatched = sorted({p.summary for p in pickups if not p.categories})
        return pickups

    def load_bytes(self, data: bytes, source: str) -> int:
        """Prüft und übernimmt neue Kalenderdaten. Wirft bei ungültigen Daten."""
        pickups = self._reparse(data, require_events=True)  # wirft ValueError
        write_bytes(self.ics_path, data)
        self.info.source = source
        self.info.loaded_at = dt.datetime.now(self.tz).isoformat(timespec="seconds")
        self.info.last_error = ""
        self._save_meta()
        log.info("Kalender geladen aus %s: %d Termine", source, len(pickups))
        return len(pickups)

    def fetch_url(self, url: str, timeout: float = 30) -> int:
        url = "https://" + url[len("webcal://"):] if url.startswith("webcal://") else url
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hauswart/0.1"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read(5_000_000)
            return self.load_bytes(data, url)
        except Exception as exc:
            self.info.last_error = f"Abruf fehlgeschlagen: {exc}"
            self._save_meta()
            log.warning("Kalenderabruf von %s fehlgeschlagen: %s", url, exc)
            raise

    def refresh_categories(self) -> None:
        """Nach Änderung der Suchbegriffe Zuordnung neu berechnen."""
        if self.ics_path.exists():
            self._reparse(self.ics_path.read_bytes())
            self._save_meta()

    def _save_meta(self) -> None:
        write_json(self.meta_path, self.info.__dict__)

    # -- Abfragen ----------------------------------------------------------
    def pickups(self) -> list[Pickup]:
        with self._lock:
            return list(self._pickups)

    def upcoming(self, now: dt.datetime, limit: int = 10) -> list[Pickup]:
        today = now.date()
        return [p for p in self.pickups() if p.date >= today][:limit]

    def coverage_warning(self, today: dt.date, warn_days: int = 30) -> str:
        """Hinweis, wenn der Kalender bald endet (Datei muss von Hand erneuert werden)."""
        dates = [p.date for p in self.pickups() if p.categories]
        if not dates:
            return "Kein Abfuhrkalender geladen. Bitte eine ICS-Datei hochladen."
        last = max(dates)
        if last < today:
            return f"Der Abfuhrkalender ist abgelaufen (letzter Termin {last:%d.%m.%Y}). Bitte die neue Datei hochladen."
        if (last - today).days <= warn_days:
            return f"Der Abfuhrkalender endet am {last:%d.%m.%Y}. Bitte rechtzeitig die neue Datei hochladen."
        return ""

    def dismissed(self) -> list[str]:
        with self._lock:
            return list(self._dismissed)

    def dismiss(self, days: Iterable[dt.date]) -> None:
        cutoff = (self._today() - dt.timedelta(days=PAST_DAYS)).isoformat()
        with self._lock:
            merged = set(self._dismissed) | {d.isoformat() for d in days}
            self._dismissed = sorted(d for d in merged if d >= cutoff)
            update_json(self.state_path, "dismissed", self._dismissed)

    def undismiss(self, day: dt.date) -> None:
        with self._lock:
            self._dismissed = [d for d in self._dismissed if d != day.isoformat()]
            update_json(self.state_path, "dismissed", self._dismissed)
