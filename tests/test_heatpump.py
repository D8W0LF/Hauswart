import datetime as dt
import struct

import pytest

from hauswart.config import HeatpumpConfig
from hauswart.heatpump import HeatpumpMonitor, decode_float, mode_text, HP_MODES


def float_words(value: float) -> list[int]:
    hi, lo = struct.unpack(">HH", struct.pack(">f", value))
    return [lo, hi]  # IDM: Low-Word zuerst


class FakeReader:
    def __init__(self, regs: dict[tuple[str, int], int], fail: bool = False):
        self.regs = regs
        self.fail = fail

    def read(self, kind, address, count):
        if self.fail:
            raise ConnectionError("Timeout")
        return [self.regs.get((kind, address + i), 0) for i in range(count)]

    def close(self):
        pass


def nav2_regs(sum_alarm=0, message=0, temp=3.5, mode=1):
    regs = {("holding", 1004): message, ("holding", 1005): 1, ("holding", 1090): mode, ("holding", 1099): sum_alarm}
    lo, hi = float_words(temp)
    regs[("holding", 1000)], regs[("holding", 1001)] = lo, hi
    return regs


def make_monitor(tmp_path, reader, profile="navigator_2"):
    cfg = HeatpumpConfig(enabled=True, host="x", profile=profile, offline_after_failures=2)
    clock = lambda: dt.datetime(2027, 1, 1, 12, 0)  # noqa: E731
    return HeatpumpMonitor(cfg, tmp_path / "state.json", clock, reader_factory=lambda _: reader)


def test_decode_float_low_word_first():
    assert decode_float(*float_words(-7.25)) == pytest.approx(-7.25)


def test_mode_text_bits():
    assert mode_text(1, HP_MODES) == "Heizen"
    assert mode_text(5, HP_MODES) == "Heizen + Warmwasser"


def test_navigator2_ok(tmp_path):
    s = make_monitor(tmp_path, FakeReader(nav2_regs())).poll_once()
    assert s.online and not s.fault and not s.message
    assert s.outdoor_temp == 3.5 and s.hp_mode == "Heizen" and s.system_mode == "Automatik"


def test_navigator2_fault_and_clear_recorded(tmp_path):
    reader = FakeReader(nav2_regs(sum_alarm=1, message=231))
    mon = make_monitor(tmp_path, reader)
    s = mon.poll_once()
    assert s.fault and s.error_number == 231
    mon.poll_once()  # gleiche Störung -> kein neuer Eintrag
    reader.regs = nav2_regs()
    s = mon.poll_once()
    assert not s.fault
    assert [h["kind"] for h in s.history] == ["cleared", "fault"]
    # Verlauf überlebt Neustart
    assert len(make_monitor(tmp_path, reader).status.history) == 2


def test_message_without_sum_alarm(tmp_path):
    s = make_monitor(tmp_path, FakeReader(nav2_regs(message=45))).poll_once()
    assert s.message and not s.fault


def test_offline_after_failures(tmp_path):
    reader = FakeReader(nav2_regs(), fail=True)
    mon = make_monitor(tmp_path, reader)
    assert mon.poll_once().reachable  # 1 Fehler: noch tolerant
    s = mon.poll_once()
    assert not s.reachable and s.history[0]["kind"] == "offline"
    reader.fail = False
    s = mon.poll_once()
    assert s.reachable and s.history[0]["kind"] == "online"


def test_navigator_1x(tmp_path):
    lo, hi = float_words(-2.0)
    regs = {("input", 1000): lo, ("input", 1001): hi, ("input", 1500): 0x0C0C, ("input", 1501): 0x0101}
    s = make_monitor(tmp_path, FakeReader(regs), profile="navigator_1x").poll_once()
    assert s.fault and s.error_number == 12 and s.hp_mode == "Heizen" and s.outdoor_temp == -2.0


def test_active_fault_not_relogged_after_restart(tmp_path):
    reader = FakeReader(nav2_regs(sum_alarm=1, message=231))
    make_monitor(tmp_path, reader).poll_once()
    s = make_monitor(tmp_path, reader).poll_once()
    assert len(s.history) == 1


class SparseNavigatorReader(FakeReader):
    """Verhält sich wie ein echter Navigator: 1091..1098 sind nicht belegt."""

    def read(self, kind, address, count):
        if kind == "holding" and any(1091 <= a <= 1098 for a in range(address, address + count)):
            raise IOError(f"Modbus-Fehler bei Register {address}: Illegal Data Address")
        return super().read(kind, address, count)


def test_navigator2_skips_unmapped_registers(tmp_path):
    from hauswart.heatpump import read_navigator_2

    reading = read_navigator_2(SparseNavigatorReader(nav2_regs(sum_alarm=1, mode=4)))
    assert reading.fault is True
    assert reading.hp_mode == 4
