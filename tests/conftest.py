from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def ics_bytes() -> bytes:
    return (FIXTURES / "abfall.ics").read_bytes()
