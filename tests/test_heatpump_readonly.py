"""Absicherung: Hauswart darf niemals schreibend auf die Wärmepumpe zugreifen."""

import ast
from pathlib import Path

import pytest

from hauswart.config import HeatpumpConfig
from hauswart.heatpump import ALLOWED_FUNCTION_CODES, PymodbusReader

PKG = Path(__file__).resolve().parent.parent / "hauswart"


def make_client():
    # Unerreichbare Adresse (TEST-NET-1): jede Anfrage muss VOR dem Senden scheitern
    reader = PymodbusReader(HeatpumpConfig(enabled=True, host="192.0.2.1", timeout=0.2))
    return reader._client


def test_only_read_function_codes_allowed():
    assert ALLOWED_FUNCTION_CODES == {0x03, 0x04}


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.write_register(1005, 0),
        lambda c: c.write_registers(1005, [0]),
        lambda c: c.write_coil(0, True),
        lambda c: c.write_coils(0, [True]),
        lambda c: c.readwrite_registers(read_address=1000, read_count=1, write_address=1005, values=[0]),
        lambda c: c.mask_write_register(address=1005, and_mask=0, or_mask=0),
        lambda c: c.read_coils(0),
    ],
)
def test_client_rejects_everything_but_reads(call):
    with pytest.raises(PermissionError):
        call(make_client())


def test_reader_rejects_unknown_register_kind():
    reader = PymodbusReader(HeatpumpConfig(enabled=True, host="192.0.2.1"))
    with pytest.raises(ValueError):
        reader.read("coil", 0, 1)


def test_no_write_calls_in_source():
    """Kein Modul ruft eine Modbus-Schreibfunktion auf."""
    offenders = []
    for path in PKG.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr.startswith(
                ("write_register", "write_coil", "readwrite_", "mask_write")
            ):
                offenders.append(f"{path.name}:{node.lineno} {node.attr}")
    assert offenders == []
