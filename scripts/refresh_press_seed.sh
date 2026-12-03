#!/bin/bash
# S&P-Seed vom Mac aus auffrischen (launchd: scripts/com.indexradar.pressseed.plist).
#
# press.spglobal.com sperrt Rechenzentrums-IPs (GitHub Actions, Hetzner) mit 403,
# der private Anschluss kommt durch. Dieser Job holt die Meldungen deshalb hier
# und schiebt data/sp_press_seed.json ins Repository - aber nur, wenn es sich
# lohnt:
#   * Inhalt geaendert (neue Ankuendigung)  -> committen, pushen und den
#                                             Dashboard-Workflow sofort anstossen
#   * Inhalt gleich, Seed aelter als 3 Tage -> committen und pushen, damit die
#                                             7-Tage-Grenze in validate.py nicht
#                                             greift, solange S&P nichts meldet
#   * sonst                                 -> Datei verwerfen, nichts committen
#
# Committet wird nur die Seed-Datei, nur auf main und nur, wenn main sich per
# Fast-Forward auf origin/main bringen laesst. Andere lokale Aenderungen bleiben
# unangetastet.
set -uo pipefail

REPO="/Users/florianpreisenhammer/Trends/index_radar"
PY="/opt/anaconda3/bin/python3"
GH="/opt/homebrew/bin/gh"
SEED="data/sp_press_seed.json"
GH_REPO="florianpreisenhammer-blip/index-radar"
REFRESH_AFTER_DAYS="${REFRESH_AFTER_DAYS:-3}"   # per Umgebung ueberschreibbar (Test)

export PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
log() { echo "$(date '+%Y-%m-%d %H:%M:%S')  $*"; }

cd "$REPO" || { log "Repository fehlt: $REPO"; exit 1; }

branch=$(git rev-parse --abbrev-ref HEAD)
if [ "$branch" != "main" ]; then
  log "Ausgecheckt ist '$branch', nicht main - uebersprungen."
  exit 0
fi
if ! git diff --quiet -- "$SEED" || ! git diff --cached --quiet; then
  log "Seed-Datei oder Index hat lokale Aenderungen - uebersprungen."
  exit 0
fi
# Abruf und Zusammenfuehren getrennt, damit das Log den Grund richtig nennt:
# ein Netzwerkfehler ist etwas anderes als ein auseinandergelaufenes main.
if ! git fetch --quiet origin main; then
  log "GitHub nicht erreichbar (Netzwerk) - uebersprungen, naechster Lauf versucht es erneut."
  exit 1
fi
if ! git merge --ff-only --quiet origin/main; then
  log "main laesst sich nicht per Fast-Forward auf origin/main bringen (lokale Commits" \
      "oder kollidierende Aenderungen) - uebersprungen."
  exit 1
fi

if ! "$PY" -m index_radar --save-press-seed; then
  log "S&P-Abruf fehlgeschlagen - nichts geaendert."
  git checkout -- "$SEED" 2>/dev/null
  exit 1
fi

verdict=$("$PY" - "$SEED" "$REFRESH_AFTER_DAYS" <<'EOF'
import json, subprocess, sys
from datetime import datetime, timezone
path, max_age = sys.argv[1], float(sys.argv[2])
new = json.load(open(path))
try:
    old = json.loads(subprocess.run(["git", "show", f"HEAD:{path}"],
                                    capture_output=True, check=True, text=True).stdout)
except Exception:
    print("changed"); sys.exit()
strip = lambda b: {k: v for k, v in b.items() if k != "fetched_at"}
if strip(new) != strip(old):
    print("changed")
else:
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(old["fetched_at"])).total_seconds() / 86400
    print("stale" if age > max_age else f"fresh {age:.1f}")
EOF
)

case "$verdict" in
  changed) msg="S&P-Seed: neue Indexaenderungen" ;;
  stale)   msg="S&P-Seed: Alter auffrischen" ;;
  *)
    git checkout -- "$SEED"
    # Ein frueherer Push kann gescheitert sein. Nachholen - aber nur, wenn alle
    # ungepushten Commits ausschliesslich die Seed-Datei betreffen.
    ahead=$(git rev-list origin/main..HEAD)
    if [ -n "$ahead" ] && [ "$(git diff --name-only origin/main HEAD)" = "$SEED" ]; then
      git push --quiet origin main && log "Ausstehenden Seed-Commit nachgeschoben."
    fi
    log "Keine neuen Meldungen, Seed ${verdict#fresh } Tage alt - nichts zu tun."
    exit 0 ;;
esac

if ! git commit --quiet -m "$msg" -- "$SEED"; then
  log "Commit fehlgeschlagen."
  exit 1
fi
if ! git push --quiet origin main; then
  log "Push fehlgeschlagen - Commit bleibt lokal und geht mit dem naechsten Lauf raus."
  exit 1
fi
log "$msg - gepusht ($(git rev-parse --short HEAD))."

if [ "$verdict" = "changed" ]; then
  if "$GH" workflow run update-dashboard.yml -R "$GH_REPO"; then
    log "Dashboard-Workflow angestossen."
  else
    log "Workflow konnte nicht angestossen werden - der naechste geplante Lauf uebernimmt."
  fi
fi
