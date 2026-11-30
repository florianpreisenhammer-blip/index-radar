"""Zwischenspeicher fuer die S&P-Pressemeldungen.

Seit Ende November 2026 beantwortet press.spglobal.com Anfragen aus den
Rechenzentren von GitHub mit 403. Ohne die Meldungen fehlen dem Modell drei
Dinge auf einmal: die bereits angekuendigten Aufnahmen (der Bloom-Energy-
Fehler), die Herkunftsstatistik (der MidCap-400-Bonus faellt weg und das
Ranking kippt) und die aktuellen Groessengrenzen.

Deshalb wird jeder erfolgreiche Abruf als Paket aufbewahrt und bei einem
Ausfall das juengste verfuegbare Paket verwendet. Gesucht wird an drei Orten:

  1. lokaler Cache (SQLite)        - bei Laeufen auf dem eigenen Rechner
  2. der zuletzt veroeffentlichte  - traegt das Paket von Lauf zu Lauf weiter,
     Snapshot (data.json)            auch wenn der CI-Runner nichts behaelt
  3. data/sp_press_seed.json       - im Repository, per
                                     `python -m index_radar --save-press-seed`
                                     auf einem Rechner erzeugt, den S&P
                                     nicht sperrt

Das Paket behaelt immer seinen urspruenglichen Abrufzeitpunkt. Wie alt die
Daten sind, steht deshalb im Snapshot, und validate.py stoppt den Deploy,
sobald sie zu alt werden.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .. import cache
from ..util import get, log, now_iso
from .announcements import IndexChange
from .thresholds import Thresholds

KV_KEY = "sp_press_bundle"
KV_TTL = 60 * 24 * 3600
SEED_PATH = Path(__file__).resolve().parents[2] / "data" / "sp_press_seed.json"
PREVIOUS_SNAPSHOT_URL = os.environ.get(
    "INDEX_RADAR_PREVIOUS_SNAPSHOT", "https://index-radar.vercel.app/data.json")


def make_bundle(changes: list[IndexChange], th: Thresholds | None) -> dict:
    return {
        "fetched_at": now_iso(),
        "changes": [c.to_dict() for c in changes],
        "thresholds": th.to_dict() if th else None,
    }


def _valid(bundle) -> bool:
    return (isinstance(bundle, dict) and bool(bundle.get("fetched_at"))
            and bool(bundle.get("changes")))


def _from_kv() -> dict | None:
    return cache.kv_get(KV_KEY, KV_TTL)


def _from_previous_snapshot() -> dict | None:
    if not PREVIOUS_SNAPSHOT_URL:
        return None
    try:
        return get(PREVIOUS_SNAPSHOT_URL, tries=2).json().get("sp_press_cache")
    except Exception as exc:  # noqa: BLE001
        log.warning("Vorheriger Snapshot nicht lesbar (%s): %s", PREVIOUS_SNAPSHOT_URL, exc)
        return None


def _from_seed() -> dict | None:
    try:
        return json.loads(SEED_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception as exc:  # noqa: BLE001
        log.warning("%s nicht lesbar: %s", SEED_PATH.name, exc)
        return None


def save_seed(bundle: dict) -> Path:
    SEED_PATH.parent.mkdir(parents=True, exist_ok=True)
    SEED_PATH.write_text(json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8")
    return SEED_PATH


def age_days(bundle: dict) -> float:
    fetched = datetime.fromisoformat(bundle["fetched_at"])
    return (datetime.now(timezone.utc) - fetched).total_seconds() / 86400


def resolve(changes: list[IndexChange], th: Thresholds | None):
    """Live-Daten verwenden, wenn vorhanden, sonst das juengste Paket.

    Rueckgabe: (changes, thresholds, status, bundle). `bundle` wandert in den
    Snapshot, damit der naechste Lauf es wiederfindet.
    """
    if changes:
        if th is None:
            # Meldungsliste erreichbar, Guidelines-Meldung nicht: Grenzen aus
            # dem letzten Paket sind besser als der fest hinterlegte Wert.
            old = _best()[0]
            if old and old.get("thresholds"):
                th = _cached_thresholds(old)
        bundle = make_bundle(changes, th)
        cache.kv_set(KV_KEY, bundle)
        return changes, th, {"status": "live", "fetched_at": bundle["fetched_at"],
                             "age_days": 0.0, "origin": "press.spglobal.com"}, bundle

    bundle, origin = _best()
    if bundle is None:
        log.error("S&P-Pressemeldungen nicht abrufbar und kein Zwischenspeicher vorhanden")
        return [], th, {"status": "missing", "fetched_at": None,
                        "age_days": None, "origin": None}, None

    age = age_days(bundle)
    log.warning("S&P-Pressemeldungen nicht abrufbar - verwende Zwischenspeicher "
                "(%s, abgerufen %s, %.1f Tage alt)", origin, bundle["fetched_at"], age)
    cached = [IndexChange(**d) for d in bundle["changes"]]
    if th is None and bundle.get("thresholds"):
        th = _cached_thresholds(bundle)
    return cached, th, {"status": "cache", "fetched_at": bundle["fetched_at"],
                        "age_days": round(age, 1), "origin": origin}, bundle


def _cached_thresholds(bundle: dict) -> Thresholds:
    d = dict(bundle["thresholds"])
    d["source"] = f"S&P-Pressemeldung (Zwischenspeicher vom {bundle['fetched_at'][:10]})"
    return Thresholds(**d)


def _best() -> tuple[dict | None, str | None]:
    found = []
    for origin, loader in (("lokaler Cache", _from_kv),
                           ("vorheriger Snapshot", _from_previous_snapshot),
                           ("Repository-Seed", _from_seed)):
        b = loader()
        if _valid(b):
            found.append((b["fetched_at"], origin, b))
    if not found:
        return None, None
    _, origin, bundle = max(found, key=lambda t: t[0])
    return bundle, origin
