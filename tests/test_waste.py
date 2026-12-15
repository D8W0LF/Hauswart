import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from hauswart.settings import DEFAULT_SETTINGS
from hauswart.waste import CalendarStore, active_categories, parse_ics

TZ = ZoneInfo("Europe/Berlin")
CATS = DEFAULT_SETTINGS["categories"]
DISPLAY = DEFAULT_SETTINGS["display"]  # Vortag 15:00 bis Abholtag 10:00


def test_parse_ics_resolves_recurrence_and_categories(ics_bytes):
    pickups = parse_ics(ics_bytes, CATS, dt.date(2027, 1, 1))
    rest = [p for p in pickups if p.categories == ("rest",)]
    assert len(rest) == 10
    assert rest[1].date == dt.date(2027, 1, 19)
    assert {p.categories for p in pickups if p.date == dt.date(2027, 1, 5)} == {("rest",), ("bio",)}
    assert any(p.summary == "Schadstoffmobil" and p.categories == () for p in pickups)


@pytest.mark.parametrize(
    "now, expected",
    [
        (dt.datetime(2027, 1, 4, 14, 59, tzinfo=TZ), []),
        (dt.datetime(2027, 1, 4, 15, 0, tzinfo=TZ), ["rest", "bio"]),
        (dt.datetime(2027, 1, 5, 9, 59, tzinfo=TZ), ["rest", "bio"]),
        (dt.datetime(2027, 1, 5, 10, 0, tzinfo=TZ), []),
        (dt.datetime(2027, 1, 11, 20, 0, tzinfo=TZ), ["papier"]),
        (dt.datetime(2027, 1, 14, 20, 0, tzinfo=TZ), []),  # Schadstoffmobil ist keiner Tonne zugeordnet
    ],
)
def test_active_categories_window(ics_bytes, now, expected):
    pickups = parse_ics(ics_bytes, CATS, dt.date(2027, 1, 1))
    keys, _ = active_categories(pickups, now, DISPLAY)
    assert sorted(keys) == sorted(expected)


def test_dismissed_day_is_hidden(ics_bytes):
    pickups = parse_ics(ics_bytes, CATS, dt.date(2027, 1, 1))
    now = dt.datetime(2027, 1, 4, 18, 0, tzinfo=TZ)
    keys, days = active_categories(pickups, now, DISPLAY, dismissed=["2027-01-05"])
    assert keys == [] and days == []


def test_store_rejects_invalid_upload_and_keeps_old(tmp_path, ics_bytes):
    store = CalendarStore(tmp_path, TZ, lambda: CATS)
    store.load_bytes(ics_bytes, "upload")
    count = len(store.pickups())
    with pytest.raises(ValueError):
        store.load_bytes(b"kein Kalender", "upload")
    with pytest.raises(ValueError):
        store.load_bytes(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", "upload")
    assert len(store.pickups()) == count
    # Neu laden aus dem Datenverzeichnis
    again = CalendarStore(tmp_path, TZ, lambda: CATS)
    assert len(again.pickups()) == count


def test_store_dismiss_persists(tmp_path, ics_bytes):
    store = CalendarStore(tmp_path, TZ, lambda: CATS)
    store.dismiss([dt.datetime.now(TZ).date()])
    assert CalendarStore(tmp_path, TZ, lambda: CATS).dismissed() == [dt.datetime.now(TZ).date().isoformat()]


def test_coverage_warning(tmp_path, ics_bytes):
    store = CalendarStore(tmp_path, TZ, lambda: CATS)
    assert "Kein Abfuhrkalender" in store.coverage_warning(dt.date(2027, 1, 1))
    store._reparse(ics_bytes)  # Fixture endet mit Restmüll am 11.05.2027
    assert store.coverage_warning(dt.date(2027, 1, 1)) == ""
    assert "endet am 11.05.2027" in store.coverage_warning(dt.date(2027, 4, 20))
    assert "abgelaufen" in store.coverage_warning(dt.date(2027, 6, 1))
