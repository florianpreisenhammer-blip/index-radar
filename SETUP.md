# Automatische Aktualisierung einrichten

Ziel: Die veroeffentlichte Seite rechnet sich zweimal taeglich selbst neu, ohne
dass du etwas hochlaedst. Dafuer laeuft die Python-Pipeline in GitHub Actions und
schiebt das fertige Ergebnis per Vercel-CLI nach Vercel.

Einmalig, danach laeuft es von allein. Dauer: ungefaehr 10 Minuten.

---

## 0. Git auf dem Mac freischalten (einmalig)

`git` ist aktuell blockiert, weil die Xcode-Lizenz nicht bestaetigt ist:

```bash
sudo xcodebuild -license
```

Mit Leertaste bis ans Ende blaettern, `agree` tippen. Danach:

```bash
git --version
```

## 1. Eigenes Repository anlegen

**Wichtig:** Nicht das `Trends`-Repository hochladen. Dort liegen der
Firebase-Admin-Schluessel und der APNs-Key (`AuthKey_*.p8`) im Klartext - auf
GitHub waeren die kompromittiert. `index_radar/` ist komplett eigenstaendig und
enthaelt keine Geheimnisse.

```bash
cd ~/Trends/index_radar
git init -b main
git add .
git commit -m "Index-Radar: S&P-Aufnahmeprognose"
```

Dann auf GitHub ein **neues, privates** Repository anlegen (z. B. `index-radar`),
ohne README/Lizenz, und pushen:

```bash
git remote add origin https://github.com/<dein-benutzername>/index-radar.git
git push -u origin main
```

## 2. Vercel-Projekt anlegen

```bash
npm i -g vercel
vercel login
cd ~/Trends/index_radar
vercel link --yes --project index-radar --scope <dein-team>
```

`vercel link` legt `.vercel/project.json` an - darin stehen `orgId` und
`projectId`, die der Actions-Job braucht.

**Token holen:** [vercel.com/account/settings/tokens](https://vercel.com/account/settings/tokens)
-> "Create Token", Geltungsbereich auf das Team setzen. Der Wert wird nur
einmal angezeigt.

## 3. Secrets im Repository hinterlegen

```bash
gh secret set VERCEL_TOKEN                      # fragt den Wert interaktiv ab
gh secret set VERCEL_ORG_ID --body "<orgId>"
gh secret set VERCEL_PROJECT_ID --body "<projectId>"
```

| Name | Wert |
|---|---|
| `VERCEL_TOKEN` | das Token aus Schritt 2 |
| `VERCEL_ORG_ID` | `orgId` aus `.vercel/project.json` |
| `VERCEL_PROJECT_ID` | `projectId` aus `.vercel/project.json` |

## 4. Erstmals ausloesen

Repository -> Actions -> "Dashboard aktualisieren und deployen" ->
"Run workflow". Der Lauf dauert zwei bis drei Minuten. In der
Zusammenfassung stehen danach die Vercel-Adresse und der Datenstand.

Ab dann laeuft er automatisch:

- werktags und samstags um 06:00 UTC (08:00 deutscher Sommerzeit),
- werktags um 22:30 UTC - S&P veroeffentlicht Indexaenderungen fast immer
  nach US-Boersenschluss, dieser Lauf hat sie also am selben Abend.

---

## Was passiert, wenn etwas schiefgeht

Yahoo Finance drosselt Abfragen aus Rechenzentren gelegentlich - und
GitHub-Actions-Laeufer sind genau das. Dagegen sind drei Stufen eingebaut:

1. **Rueckfallquelle:** faellt der Yahoo-Screener aus, nutzt die Pipeline die
   offizielle Nasdaq-Symboldatei plus Sammelabfragen.
2. **Drei Anlaeufe** mit je drei Minuten Pause.
3. **Plausibilitaetspruefung** (`index_radar/validate.py`): stimmen Universum,
   Mitgliederzahlen und Kandidatenzahlen nicht, bricht der Job mit Exit-Code 2
   ab - **deployed wird dann nichts**. Die alte Seite bleibt online, mit ihrem
   sichtbaren (dann aelteren) Datenstand.

### S&P sperrt den CI-Laeufer (403)

Seit dem 28.11.2026 antwortet `press.spglobal.com` den GitHub-Laeufern mit
403, vom eigenen Rechner aus funktioniert es weiter. Ohne diese Meldungen
fehlen die angekuendigten Aufnahmen und die Herkunftsstatistik, und das
Ranking kippt. Deshalb greift dann ein Zwischenspeicher
(`index_radar/sources/press_cache.py`): der zuletzt veroeffentlichte Snapshot
oder `data/sp_press_seed.json` im Repository. Die Seite zeigt im Fuss an,
wenn sie mit dem Zwischenspeicher gerechnet wurde.

Den Seed frischt ein launchd-Job auf dem Mac auf, zweimal taeglich um 12:00
und 23:45 Uhr (`scripts/refresh_press_seed.sh`, `scripts/com.indexradar.pressseed.plist`).
Er pusht nur, wenn S&P etwas Neues gemeldet hat (dann stoesst er auch den
Dashboard-Workflow sofort an) oder wenn der Seed aelter als 3 Tage ist.
Log: `scripts/launchd_logs/pressseed.log`. Einrichten und Abschalten: siehe
Kommentar in der plist.

Ist der Zwischenspeicher trotzdem aelter als 7 Tage (Mac laenger aus), stoppt
die Plausibilitaetspruefung den Deploy. Dann von Hand auffrischen. Die Befehle muessen im
Projektordner laufen, nicht im uebergeordneten `Trends`-Ordner, sonst findet
Python das Paket nicht:

```bash
cd ~/Trends/index_radar
python3 -m index_radar --save-press-seed
git add data/sp_press_seed.json && git commit -m "S&P-Seed auffrischen" && git push
```

GitHub schickt dir bei fehlgeschlagenen Laeufen automatisch eine E-Mail. Der
gebaute Export haengt als Artefakt am Lauf, auch wenn das Deployen scheitert.

## Kosten

Privates Repository: 2.000 Actions-Minuten pro Monat inklusive. Dieser Job
braucht ungefaehr 3 Minuten pro Lauf, also rund 150 Minuten im Monat.
Vercel: im Hobby-Tarif enthalten. Da `.vercel/output` fertig angeliefert wird
(Build Output API), laeuft auf Vercel kein Build - es werden nur zwei statische
Dateien ausgeliefert.
