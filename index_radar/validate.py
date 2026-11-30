"""Plausibilitaetspruefung eines Snapshots vor dem Deploy.

Im automatisierten Lauf gibt es niemanden, der das Ergebnis anschaut. Wenn
Yahoo drosselt oder Wikipedia eine Tabelle umbaut, soll der Job abbrechen -
und nicht eine halbleere Seite veroeffentlichen.

Zwei Arten von Befunden werden unterschieden:

  Problem  - blockiert den Deploy. Nur fuer Fehler, die deterministisch auf
             einen Defekt hindeuten (Datenquelle leer, Mitgliederliste
             unvollstaendig, Kandidaten verschwunden).
  Hinweis  - wird protokolliert, blockiert aber nicht. Fuer Kennzahlen, die
             von Natur aus schwanken. Ein blockierender Deploy auf Basis einer
             Stichprobe von drei bis zehn Faellen wuerde oefter falschen Alarm
             ausloesen als echte Fehler finden - und das ausgerechnet in der
             Woche des Quartals-Rebalance, in der das Dashboard am meisten wert
             ist.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import INDEX_SPECS

MIN_UNIVERSE = 2500
MIN_MEMBER_RATIO = 0.9          # je Index mind. 90 % der erwarteten Mitglieder
MIN_ELIGIBLE = {"sp500": 20, "sp100": 50, "sp400": 40, "sp600": 60}
MAX_FAILED_RATIO = 0.25         # Anteil Titel ohne Fundamentaldaten

# Selbstkontrolle: score_index() bewertet jede bereits von S&P angekuendigte
# Aufnahme rueckwirkend (Schattenrang), bevor die Ankuendigung bekannt war.
# Genau diese Pruefung haette die beiden Fehler verhindert, die den Anstoss
# fuer dieses Projekt gaben (Bloom Energy als Kandidat trotz Ankuendigung,
# Illumina nie als Kandidat sichtbar) - deshalb wird sie hier zum Deploy-Gate.
MIN_VALIDATION_SAMPLE = 3       # erst ab so vielen pruefbaren Ankuendigungen werten

# Blockierend: ein angekuendigter Titel, den das Modell gar nicht als Kandidat
# fuehrt, bedeutet einen Defekt in der Eligibility-Pruefung - genau der Fehler,
# durch den Illumina nie auftauchte. Beim SmallCap 600 ist die Schwelle hoeher,
# weil S&P dort regelmaessig Titel unterhalb des eigenen Richtwerts aufnimmt.
MAX_MISS_RATIO = {"sp500": 0.3, "sp100": 0.3, "sp400": 0.3, "sp600": 0.5}

# Nur Hinweis: wie oft lag eine angekuendigte Aufnahme vorher in den Top 25?
# Die Werte liegen deutlich unter dem gemessenen Niveau des Septembers
# (500: 3/3, 100: 4/4, 400: 2/4, 600: 1/10) - sie sollen einen Einbruch
# anzeigen, nicht die normale Streuung kleiner Stichproben bestrafen.
# Der SmallCap 600 ist dabei prinzipiell schwach: rund 78 Aufnahmen pro Jahr
# aus einem Pool von ueber 3.000 Titeln sind kaum trennscharf vorhersagbar.
EXPECTED_TOP25_HIT_RATE = {"sp500": 0.5, "sp100": 0.5, "sp400": 0.25, "sp600": 0.10}

# S&P-Pressemeldungen aus dem Zwischenspeicher (sources/press_cache.py): eine
# Woche alt ist vertretbar - die bekannten Ankuendigungen bleiben gueltig, es
# fehlen nur neue. Danach waere die Seite still veraltet, also lieber Stopp.
MAX_PRESS_CACHE_DAYS = 7

# Indizes, deren Herkunftsstatistik aus den Pressemeldungen kommt. Ist sie leer,
# faellt der Faktor "Herkunftsindex" fuer alle Kandidaten auf denselben Wert
# und das Ranking kippt - genau das passierte ab dem 28.11.2026 unbemerkt.
FEEDER_REQUIRED = ("sp500", "sp400", "sp600")


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)   # blockieren den Deploy
    warnings: list[str] = field(default_factory=list)   # nur protokollieren

    @property
    def ok(self) -> bool:
        return not self.problems

    def __bool__(self) -> bool:          # Altverhalten: "if check(snap):"
        return bool(self.problems)

    def __iter__(self):                  # Altverhalten: "for p in check(snap):"
        return iter(self.problems)


def check(snapshot: dict) -> Report:
    report = Report()
    problems = report.problems

    universe = snapshot.get("universe_size", 0)
    if universe < MIN_UNIVERSE:
        problems.append(f"Universum nur {universe} Titel (erwartet mind. {MIN_UNIVERSE}) - "
                        f"Datenquelle vermutlich gedrosselt")

    loaded = snapshot.get("fundamentals_loaded", 0)
    failed = snapshot.get("fundamentals_failed", 0)
    if loaded and failed / loaded > MAX_FAILED_RATIO:
        problems.append(f"{failed} von {loaded} Titeln ohne Fundamentaldaten "
                        f"({failed / loaded:.0%}) - Abfragen wurden gedrosselt")

    indices = {i["index"]: i for i in snapshot.get("indices", [])}
    for key, spec in INDEX_SPECS.items():
        idx = indices.get(key)
        if idx is None:
            problems.append(f"{spec.label}: fehlt im Snapshot")
            continue
        if idx["members"] < spec.members_target * MIN_MEMBER_RATIO:
            problems.append(f"{spec.label}: nur {idx['members']} Mitglieder geladen "
                            f"(erwartet ~{spec.members_target}) - Mitgliederliste unvollstaendig")
        if idx["eligible_count"] < MIN_ELIGIBLE.get(key, 10):
            problems.append(f"{spec.label}: nur {idx['eligible_count']} qualifizierte Kandidaten")
        if idx["calibration"]["adds_per_year"] <= 0:
            problems.append(f"{spec.label}: keine Aufnahmerate ermittelt")

        validation = idx.get("validation") or {}
        checked = validation.get("checked", 0)
        missed = len(validation.get("missed", []))
        total_announced = checked + missed
        if total_announced >= MIN_VALIDATION_SAMPLE:
            miss_ratio = missed / total_announced
            if miss_ratio > MAX_MISS_RATIO.get(key, 0.3):
                problems.append(
                    f"{spec.label}: {missed} von {total_announced} angekuendigten Aufnahmen "
                    f"tauchten im Modell gar nicht als Kandidat auf ({miss_ratio:.0%}) - "
                    f"Eligibility-Pruefung vermutlich fehlerhaft")
            if checked:
                hit = validation.get("in_top25", 0) / checked
                if hit < EXPECTED_TOP25_HIT_RATE.get(key, 0.25):
                    report.warnings.append(
                        f"{spec.label}: nur {validation.get('in_top25', 0)} von {checked} "
                        f"angekuendigten Aufnahmen lagen in den Top 25 des Modells "
                        f"({hit:.0%}, erwartet mindestens "
                        f"{EXPECTED_TOP25_HIT_RATE.get(key, 0.25):.0%})")

    th = snapshot.get("thresholds") or {}
    bands = [th.get("sp600_min"), th.get("sp600_max"), th.get("sp400_min"),
             th.get("sp400_max"), th.get("sp500_min")]
    if not all(isinstance(v, (int, float)) and v > 0 for v in bands):
        problems.append("Groessengrenzen fehlen oder sind unbrauchbar")
    else:
        lo6, hi6, lo4, hi4, lo5 = bands
        if not (lo6 < hi6 and lo4 < hi4):
            problems.append("Groessenbaender sind in sich widerspruechlich")
        if abs(hi6 - lo4) > 1e6 or abs(hi4 - lo5) > 1e6:
            problems.append("Groessenbaender grenzen nicht aneinander - "
                            "vermutlich falsch gelesen")

    press = snapshot.get("sp_press")
    if press is not None:
        status = press.get("status")
        if status == "missing":
            problems.append("S&P-Pressemeldungen nicht abrufbar und kein Zwischenspeicher - "
                            "angekuendigte Aufnahmen und Herkunftsstatistik fehlen")
        elif status == "cache":
            age = press.get("age_days") or 0
            msg = (f"S&P-Pressemeldungen aus Zwischenspeicher ({press.get('origin')}, "
                   f"{age:.1f} Tage alt) - press.spglobal.com war nicht erreichbar")
            if age > MAX_PRESS_CACHE_DAYS:
                problems.append(msg + f"; aelter als {MAX_PRESS_CACHE_DAYS} Tage, "
                                "neue Ankuendigungen koennten fehlen. Abhilfe: "
                                "python -m index_radar --save-press-seed lokal ausfuehren "
                                "und data/sp_press_seed.json committen")
            else:
                report.warnings.append(msg)

    for key in FEEDER_REQUIRED:
        idx = indices.get(key)
        if idx is not None and not (idx.get("calibration") or {}).get("feeder_counts"):
            problems.append(f"{INDEX_SPECS[key].label}: Herkunftsstatistik leer - "
                            f"S&P-Pressemeldungen fehlen, Ranking waere verzerrt")

    if not snapshot.get("generated_at"):
        problems.append("Zeitstempel fehlt")
    return report
