"""Fehlerüberwachung einer IDM-Wärmepumpe (Navigator) per Modbus-TCP.

Es wird ausschließlich gelesen, nie geschrieben.

Registerbelegung (Quelle: IDM Modbus-TCP-Dokumentation, siehe README):

Navigator 2.0 / Pro / 10 – Holding-Register (FC03), Unit-ID 1
  1000  FLOAT  Außentemperatur °C (2 Register, Low-Word zuerst)
  1004  WORD   Aktuelle Meldungs-/Störungsnummer (0 = keine)
  1005  UCHAR  Betriebsart System
  1090  UCHAR  Betriebsart Wärmepumpe
  1099  UCHAR  Summenstörung Wärmepumpe (0/1)

Navigator 1.0 / 1.7 – Input-Register (FC04)
  1000  FLOAT  Außentemperatur °C
  1500  UCHAR  Aktuelle Störungsnummer (0 = keine)
  1501  UCHAR  Betriebsart Wärmepumpe
"""

from __future__ import annotations

import datetime as dt
import logging
import struct
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from .config import HeatpumpConfig
from .storage import read_json, update_json

log = logging.getLogger(__name__)

HP_MODES = {0: "Standby", 1: "Heizen", 2: "Kühlen", 4: "Warmwasser", 8: "Abtauen"}
SYSTEM_MODES = {0: "Standby", 1: "Automatik", 2: "Abwesend", 3: "Urlaub", 4: "Nur Warmwasser", 5: "Nur Heizen/Kühlen"}

HISTORY_LIMIT = 50


def decode_float(lo_word: int, hi_word: int) -> float:
    """IDM überträgt FLOAT mit dem niederwertigen Register zuerst."""
    return struct.unpack(">f", struct.pack(">HH", hi_word & 0xFFFF, lo_word & 0xFFFF))[0]


def decode_uchar(word: int) -> int:
    return word & 0xFF


def mode_text(value: int | None, table: dict[int, str]) -> str:
    if value is None:
        return "–"
    if value in table:
        return table[value]
    # Wärmepumpen-Betriebsart kann Bitkombinationen enthalten
    parts = [name for bit, name in table.items() if bit and value & bit]
    return " + ".join(parts) if parts else f"Unbekannt ({value})"


@dataclass
class HeatpumpReading:
    fault: bool
    error_number: int
    hp_mode: int | None = None
    system_mode: int | None = None
    outdoor_temp: float | None = None


@dataclass
class HeatpumpStatus:
    enabled: bool = False
    online: bool = False          # letzte Abfrage erfolgreich
    reachable: bool = True        # False nach mehreren Fehlschlägen in Folge
    fault: bool = False           # Summenstörung / Störungsnummer aktiv
    message: bool = False         # Meldungsnummer ohne Summenstörung
    error_number: int = 0
    hp_mode: str = "–"
    system_mode: str = "–"
    outdoor_temp: float | None = None
    last_update: str = ""
    last_error: str = ""
    consecutive_failures: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ModbusReader(Protocol):
    def read(self, kind: str, address: int, count: int) -> list[int]: ...
    def close(self) -> None: ...


class PymodbusReader:
    """Dünne Hülle um pymodbus, damit Tests ohne Netzwerk auskommen."""

    def __init__(self, cfg: HeatpumpConfig):
        from pymodbus.client import ModbusTcpClient

        self._unit = cfg.unit_id
        self._client = ModbusTcpClient(cfg.host, port=cfg.port, timeout=cfg.timeout, retries=1)

    def read(self, kind: str, address: int, count: int) -> list[int]:
        if not self._client.connected and not self._client.connect():
            raise ConnectionError("Verbindung zur Wärmepumpe fehlgeschlagen")
        fn = self._client.read_holding_registers if kind == "holding" else self._client.read_input_registers
        rr = fn(address, count=count, device_id=self._unit)
        if rr.isError():
            raise IOError(f"Modbus-Fehler bei Register {address}: {rr}")
        return list(rr.registers)

    def close(self) -> None:
        self._client.close()


def read_navigator_2(reader: ModbusReader) -> HeatpumpReading:
    base = reader.read("holding", 1000, 6)      # 1000..1005
    status = reader.read("holding", 1090, 10)   # 1090..1099
    return HeatpumpReading(
        fault=decode_uchar(status[9]) != 0,
        error_number=base[4],
        hp_mode=decode_uchar(status[0]),
        system_mode=decode_uchar(base[5]),
        outdoor_temp=round(decode_float(base[0], base[1]), 1),
    )


def read_navigator_1x(reader: ModbusReader) -> HeatpumpReading:
    temp = reader.read("input", 1000, 2)
    status = reader.read("input", 1500, 2)      # 1500..1501
    err = decode_uchar(status[0])
    return HeatpumpReading(
        fault=err != 0,
        error_number=err,
        hp_mode=decode_uchar(status[1]),
        outdoor_temp=round(decode_float(temp[0], temp[1]), 1),
    )


PROFILES: dict[str, Callable[[ModbusReader], HeatpumpReading]] = {
    "navigator_2": read_navigator_2,
    "navigator_1x": read_navigator_1x,
}


class HeatpumpMonitor:
    def __init__(
        self,
        cfg: HeatpumpConfig,
        state_path: Path,
        clock: Callable[[], dt.datetime],
        reader_factory: Callable[[HeatpumpConfig], ModbusReader] = PymodbusReader,
    ):
        self.cfg = cfg
        self.state_path = state_path
        self.clock = clock
        self._reader_factory = reader_factory
        self._reader: ModbusReader | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status = HeatpumpStatus(
            enabled=cfg.enabled,
            history=read_json(state_path, {}).get("heatpump_history", []),
        )
        # Nach einem Neustart eine weiterhin aktive Störung nicht erneut protokollieren
        last = self.status.history[0] if self.status.history else None
        if last and last["kind"] == "fault":
            self.status.fault, self.status.error_number = True, last["number"]

    # -- Abfrage -------------------------------------------------------------
    def poll_once(self) -> HeatpumpStatus:
        now = self.clock().isoformat(timespec="seconds")
        try:
            if self._reader is None:
                self._reader = self._reader_factory(self.cfg)
            reading = PROFILES[self.cfg.profile](self._reader)
        except Exception as exc:
            if self._reader is not None:
                try:
                    self._reader.close()
                except Exception:
                    pass
                self._reader = None
            with self._lock:
                s = self.status
                s.online = False
                s.consecutive_failures += 1
                s.last_error = str(exc) or exc.__class__.__name__
                was_reachable = s.reachable
                s.reachable = s.consecutive_failures < self.cfg.offline_after_failures
                if was_reachable and not s.reachable:
                    self._add_history(now, "offline", 0, s.last_error)
            log.warning("WP-Abfrage fehlgeschlagen (%d×): %s", self.status.consecutive_failures, exc)
            return self.status

        with self._lock:
            s = self.status
            if not s.reachable:
                self._add_history(now, "online", 0, "Verbindung wiederhergestellt")
            prev_fault, prev_number = s.fault, s.error_number
            s.online = True
            s.reachable = True
            s.consecutive_failures = 0
            s.last_error = ""
            s.last_update = now
            s.fault = reading.fault
            s.error_number = reading.error_number
            s.message = reading.error_number != 0 and not reading.fault
            s.hp_mode = mode_text(reading.hp_mode, HP_MODES)
            s.system_mode = mode_text(reading.system_mode, SYSTEM_MODES)
            s.outdoor_temp = reading.outdoor_temp
            if reading.fault and (not prev_fault or reading.error_number != prev_number):
                self._add_history(now, "fault", reading.error_number, "Störung aktiv")
                log.error("Wärmepumpe meldet Störung (Nr. %s)", reading.error_number)
            elif prev_fault and not reading.fault:
                self._add_history(now, "cleared", prev_number, "Störung behoben")
                log.info("Störung der Wärmepumpe behoben")
            elif s.message and reading.error_number != prev_number:
                self._add_history(now, "message", reading.error_number, "Meldung")
        return self.status

    def _add_history(self, when: str, kind: str, number: int, text: str) -> None:
        self.status.history.insert(0, {"time": when, "kind": kind, "number": number, "text": text})
        del self.status.history[HISTORY_LIMIT:]
        update_json(self.state_path, "heatpump_history", list(self.status.history))

    def snapshot(self) -> HeatpumpStatus:
        with self._lock:
            return HeatpumpStatus(**{**self.status.to_dict(), "history": list(self.status.history)})

    # -- Hintergrund-Thread --------------------------------------------------
    def start(self) -> None:
        if not self.cfg.enabled:
            log.info("Wärmepumpen-Überwachung deaktiviert")
            return
        self._thread = threading.Thread(target=self._run, name="heatpump", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(self.cfg.poll_interval)

    def stop(self) -> None:
        self._stop.set()
        if self._reader is not None:
            self._reader.close()
