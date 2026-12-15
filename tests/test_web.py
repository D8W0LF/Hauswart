import io

import pytest

from hauswart.config import Config
from hauswart.controller import Controller
from hauswart.web.app import create_app


@pytest.fixture
def client(tmp_path):
    cfg = Config(data_dir=tmp_path)
    ctrl = Controller(cfg)
    app = create_app(ctrl)
    app.config["TESTING"] = True
    return app.test_client(), ctrl


def test_pages_render(client):
    c, _ = client
    for url in ("/", "/calendar", "/settings", "/api/status"):
        assert c.get(url).status_code == 200


def test_upload_calendar(client, ics_bytes):
    c, ctrl = client
    r = c.post("/calendar/upload", data={"file": (io.BytesIO(ics_bytes), "abfall.ics")},
               content_type="multipart/form-data", follow_redirects=True)
    assert "Kalender übernommen" in r.get_data(as_text=True)
    assert ctrl.calendar.pickups()


def test_save_settings(client):
    c, ctrl = client
    form = {
        "cat_key": ["rest", "gelb"], "cat_name": ["Restmüll", "Gelber Sack"],
        "cat_color": ["#ffffff", "#ffff00"], "cat_keywords": ["Rest", "Gelb, Wertstoff"],
        "start_days_before": "1", "start_time": "18:00", "end_time": "08:00",
        "brightness": "40", "layout": "cycle", "alert_color": "#ff0000", "offline_color": "#ff00ff",
        "alert_mode": "pixel", "alert_enabled": "on",
    }
    r = c.post("/settings", data=form, follow_redirects=True)
    assert "Einstellungen gespeichert" in r.get_data(as_text=True)
    s = ctrl.settings.get()
    assert [x["key"] for x in s["categories"]] == ["rest", "gelb"]
    assert s["display"]["brightness"] == 0.4 and s["heatpump_alert"]["mode"] == "pixel"
    assert s["heatpump_alert"]["show_offline"] is False


def test_invalid_settings_rejected(client):
    c, ctrl = client
    r = c.post("/settings", data={"cat_key": ["X Y"], "cat_name": ["a"], "cat_color": ["#fff"],
                                  "cat_keywords": ["a"]}, follow_redirects=True)
    assert "Nicht gespeichert" in r.get_data(as_text=True)
    assert len(ctrl.settings.get()["categories"]) == 4


def test_basic_auth(tmp_path):
    cfg = Config(data_dir=tmp_path)
    cfg.web.username, cfg.web.password = "admin", "geheim"
    c = create_app(Controller(cfg)).test_client()
    assert c.get("/").status_code == 401
    assert c.get("/", auth=("admin", "geheim")).status_code == 200


def test_icons_and_manifest(client):
    c, _ = client
    m = c.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.get_json()["name"] == "Hauswart"
    for icon in m.get_json()["icons"]:
        assert c.get(icon["src"]).status_code == 200
    assert 'rel="apple-touch-icon"' in c.get("/").get_data(as_text=True)


def test_fault_shown_outside_display_window(client):
    """Störung leuchtet unabhängig vom Leuchtzeitraum (kein Kalender geladen)."""
    import datetime as dt
    _, ctrl = client
    ctrl.heatpump.status.enabled = True
    ctrl.heatpump.status.fault = True
    frame, _ = ctrl.frame(dt.datetime(2027, 3, 3, 3, 0, tzinfo=ctrl.tz), t=0.2)
    assert set(frame) == {(255, 0, 0)}
    frame, _ = ctrl.frame(dt.datetime(2027, 3, 3, 3, 0, tzinfo=ctrl.tz), t=1.2)
    assert set(frame) == {(255, 0, 0)}


def test_legacy_blink_mode_migrated(tmp_path):
    from hauswart.settings import SettingsStore
    from hauswart.storage import write_json
    write_json(tmp_path / "settings.json", {"heatpump_alert": {"mode": "blink"}})
    assert SettingsStore(tmp_path / "settings.json").get()["heatpump_alert"]["mode"] == "full"
