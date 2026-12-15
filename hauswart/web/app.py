"""Weboberfläche (Flask)."""

from __future__ import annotations

import datetime as dt
import hmac
import secrets
from functools import wraps

from flask import Flask, Response, flash, jsonify, redirect, render_template, request, url_for

from ..controller import Controller
from ..led import hex_to_rgb
from ..settings import SettingsError

WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MAX_UPLOAD = 5 * 1024 * 1024


def _secret_key(ctrl: Controller) -> str:
    path = ctrl.cfg.data_dir / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip()


def create_app(ctrl: Controller) -> Flask:
    app = Flask(__name__)
    app.config["SECRET_KEY"] = _secret_key(ctrl)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD
    web = ctrl.cfg.web

    def auth_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if web.username:
                a = request.authorization
                ok = a is not None and hmac.compare_digest(a.username or "", web.username) \
                    and hmac.compare_digest(a.password or "", web.password)
                if not ok:
                    return Response("Anmeldung erforderlich", 401,
                                    {"WWW-Authenticate": 'Basic realm="Hauswart"'})
            return view(*args, **kwargs)
        return wrapper

    @app.template_filter("datum")
    def datum(d: dt.date) -> str:
        return f"{WEEKDAYS[d.weekday()]}, {d:%d.%m.%Y}"

    @app.template_filter("zeit")
    def zeit(value: str) -> str:
        if not value:
            return "–"
        try:
            return f"{dt.datetime.fromisoformat(value):%d.%m.%Y %H:%M:%S}"
        except ValueError:
            return value

    @app.context_processor
    def inject():
        return {"categories": {c["key"]: c for c in ctrl.settings.get()["categories"]}}

    @app.get("/manifest.webmanifest")
    def manifest():
        # ohne Login, damit Browser das Homescreen-Icon laden können
        return jsonify({
            "name": "Hauswart",
            "short_name": "Hauswart",
            "start_url": url_for("index"),
            "display": "standalone",
            "background_color": "#1e293b",
            "theme_color": "#1e293b",
            "icons": [
                {"src": url_for("static", filename=f"icon-{n}.png"), "sizes": f"{n}x{n}", "type": "image/png"}
                for n in (192, 512)
            ] + [{"src": url_for("static", filename="icon.svg"), "sizes": "any", "type": "image/svg+xml"}],
        }), 200, {"Content-Type": "application/manifest+json"}

    @app.get("/favicon.ico")
    def favicon():
        return redirect(url_for("static", filename="icon-32.png"))

    # -- Status ----------------------------------------------------------------
    def status_payload() -> dict:
        keys, days = ctrl.current_waste()
        hp = ctrl.heatpump.snapshot().to_dict()
        hp["history"] = hp["history"][:10]
        return {
            "time": ctrl.now().isoformat(timespec="seconds"),
            "waste": {"active": keys, "days": [d.isoformat() for d in days]},
            "heatpump": hp,
            "leds": ["#%02x%02x%02x" % c for c in ctrl.driver.last_frame],
        }

    @app.get("/")
    @auth_required
    def index():
        now = ctrl.now()
        return render_template(
            "index.html",
            status=status_payload(),
            upcoming=ctrl.calendar.upcoming(now, 8),
            dismissed=set(ctrl.calendar.dismissed()),
            today=now.date(),
            calendar_warning=ctrl.calendar.coverage_warning(now.date()),
        )

    @app.get("/api/status")
    @auth_required
    def api_status():
        return jsonify(status_payload())

    @app.post("/dismiss")
    @auth_required
    def dismiss():
        days = ctrl.dismiss_current()
        flash("Anzeige ausgeschaltet – danke fürs Rausstellen!" if days else "Gerade ist keine Tonne fällig.")
        return redirect(url_for("index"))

    @app.post("/undismiss/<day>")
    @auth_required
    def undismiss(day: str):
        ctrl.calendar.undismiss(dt.date.fromisoformat(day))
        return redirect(url_for("index"))

    # -- Kalender --------------------------------------------------------------
    @app.get("/calendar")
    @auth_required
    def calendar():
        now = ctrl.now()
        return render_template(
            "calendar.html",
            info=ctrl.calendar.info,
            upcoming=ctrl.calendar.upcoming(now, 60),
            url=ctrl.settings.get()["calendar"]["url"],
            calendar_warning=ctrl.calendar.coverage_warning(now.date()),
        )

    @app.post("/calendar/upload")
    @auth_required
    def calendar_upload():
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Bitte eine Kalenderdatei (.ics) auswählen.", "error")
            return redirect(url_for("calendar"))
        try:
            n = ctrl.calendar.load_bytes(f.read(), f"Upload: {f.filename}")
            flash(f"Kalender übernommen: {n} Termine.")
        except Exception as exc:
            flash(f"Datei konnte nicht gelesen werden: {exc}", "error")
        return redirect(url_for("calendar"))

    @app.post("/calendar/url")
    @auth_required
    def calendar_url():
        s = ctrl.settings.get()
        s["calendar"]["url"] = request.form.get("url", "")
        s["calendar"]["refresh_hours"] = request.form.get("refresh_hours", s["calendar"]["refresh_hours"])
        try:
            s = ctrl.settings.update(s)
        except (SettingsError, ValueError) as exc:
            flash(str(exc), "error")
            return redirect(url_for("calendar"))
        if s["calendar"]["url"]:
            try:
                n = ctrl.calendar.fetch_url(s["calendar"]["url"])
                flash(f"Adresse gespeichert und abgerufen: {n} Termine.")
            except Exception as exc:
                flash(f"Adresse gespeichert, Abruf fehlgeschlagen: {exc}", "error")
        else:
            flash("Automatischer Abruf deaktiviert.")
        return redirect(url_for("calendar"))

    # -- Einstellungen ---------------------------------------------------------
    @app.get("/settings")
    @auth_required
    def settings():
        return render_template("settings.html", s=ctrl.settings.get(), hp_enabled=ctrl.cfg.heatpump.enabled)

    @app.post("/settings")
    @auth_required
    def settings_save():
        f = request.form
        s = ctrl.settings.get()
        cats = []
        for key, name, color, kws in zip(
            f.getlist("cat_key"), f.getlist("cat_name"), f.getlist("cat_color"), f.getlist("cat_keywords")
        ):
            if not (key.strip() or name.strip()):
                continue
            cats.append({
                "key": key.strip().lower(),
                "name": name.strip(),
                "color": color,
                "keywords": [k.strip() for k in kws.split(",")],
            })
        s["categories"] = cats
        d = s["display"]
        for k in ("start_days_before", "start_time", "end_time", "layout"):
            d[k] = f.get(k, d[k])
        d["brightness"] = int(f.get("brightness", int(d["brightness"] * 100))) / 100
        h = s["heatpump_alert"]
        h["color"] = f.get("alert_color", h["color"])
        h["offline_color"] = f.get("offline_color", h["offline_color"])
        h["mode"] = f.get("alert_mode", h["mode"])
        for k in ("enabled", "alert_on_message", "show_offline"):
            h[k] = f.get(f"alert_{k}") == "on"
        try:
            ctrl.settings.update(s)
            ctrl.calendar.refresh_categories()
            flash("Einstellungen gespeichert.")
        except (SettingsError, ValueError) as exc:
            flash(f"Nicht gespeichert: {exc}", "error")
        return redirect(url_for("settings"))

    @app.post("/settings/test")
    @auth_required
    def settings_test():
        what = request.form.get("what", "")
        s = ctrl.settings.get()
        if what == "all":
            colors = [hex_to_rgb(c["color"]) for c in s["categories"]]
        elif what == "alert":
            colors = [hex_to_rgb(s["heatpump_alert"]["color"])]
        else:
            colors = [hex_to_rgb(c["color"]) for c in s["categories"] if c["key"] == what]
        ctrl.preview(colors)
        flash("Farbtest läuft 10 Sekunden.")
        return redirect(url_for("settings"))

    return app
