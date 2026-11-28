#!/usr/bin/env bash
# Deploy this checkout as the local unattended runtime, in one step.
#
#   scripts/deploy_runtime.sh [snapshot-name]
#
# Builds a wheel from a clean copy of hireme/, installs it into a new runtime
# snapshot cloned from the active one, verifies the installed code matches this
# checkout, then moves the stable `runtime` link, restarts the dashboard,
# recommissions the current rollout stage against the new code and installs the
# worker schedule (which names the stable link, so it follows later deploys).
#
# It never changes live_enabled: a paused worker stays paused. Run the full
# test suite before deploying; this script does not.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
BASE="${HIREME_LOCAL_BASE:-$HOME/.local/share/please-hire-me-local}"
DATA="${HIREME_DATA_DIR:-$BASE/applicant}"
LINK="$BASE/runtime"
DASHBOARD_LABEL="com.pleasehireme.dashboard.local"

[ -L "$LINK" ] || { echo "No runtime link at $LINK" >&2; exit 1; }
[ -f "$DATA/ledger.sqlite3" ] || { echo "No ledger at $DATA" >&2; exit 1; }
if pgrep -f -- "-m hireme --data-dir $DATA run" >/dev/null; then
  echo "A worker run is in progress; deploy after it finishes." >&2; exit 1
fi

CURRENT="$(cd "$LINK" && pwd -P)"
SOURCE_ID="$(cd "$REPO" && { git rev-parse --short HEAD; git diff HEAD -- hireme | shasum -a 256; git ls-files --others --exclude-standard hireme | xargs cat 2>/dev/null | shasum -a 256; } | shasum -a 256 | cut -c1-8)"
NAME="${1:-deploy-$SOURCE_ID-$(date +%Y%m%d%H%M)}"
TARGET="$BASE/runtimes/$NAME"
[ -e "$TARGET" ] && { echo "$TARGET already exists" >&2; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir "$WORK/src" "$WORK/wheel"
cp "$REPO/pyproject.toml" "$REPO/README.md" "$WORK/src/"
[ -f "$REPO/LICENSE" ] && cp "$REPO/LICENSE" "$WORK/src/"
rsync -a --exclude __pycache__ --exclude '*.pyc' "$REPO/hireme" "$WORK/src/"
"$REPO/.venv/bin/python" -m pip wheel --quiet --disable-pip-version-check --no-deps --no-build-isolation -w "$WORK/wheel" "$WORK/src"

echo "Cloning $CURRENT -> $TARGET"
cp -a "$CURRENT" "$TARGET"
"$TARGET/bin/python" -m pip install --quiet --disable-pip-version-check --no-deps --force-reinstall "$WORK"/wheel/*.whl
"$TARGET/bin/python" -m pip install -r "$REPO/requirements/runtime.lock"
CHANNEL="$("$TARGET/bin/python" -I -c 'import sqlite3,sys
from hireme.config import read_settings
with sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True) as db:
    print(read_settings(db)["browser_channel"])' "$DATA/ledger.sqlite3")"
if [[ "$CHANNEL" == "chromium" ]]; then
  "$TARGET/bin/python" -m patchright install chromium
fi
find "$TARGET" -name __pycache__ -path '*hireme*' -prune -exec rm -rf {} +

fingerprint() { (cd "$WORK" && "$1" -I -c 'from hireme.rollout import code_fingerprint;print(code_fingerprint())'); }
INSTALLED="$(fingerprint "$TARGET/bin/python")"
EXPECTED="$(cd "$WORK/src" && "$REPO/.venv/bin/python" -I -c 'import sys;sys.path.insert(0,".");from hireme.rollout import code_fingerprint;print(code_fingerprint())')"
if [ "$INSTALLED" != "$EXPECTED" ]; then
  echo "Installed code does not match this checkout; leaving $LINK unchanged." >&2; exit 1
fi

PREVIOUS="$CURRENT"
"$REPO/.venv/bin/python" -I -c 'import os,sys;tmp=sys.argv[2]+".next";os.path.lexists(tmp) and os.unlink(tmp);os.symlink(sys.argv[1],tmp);os.replace(tmp,sys.argv[2])' "$TARGET" "$LINK"
echo "runtime -> $TARGET (previous: $PREVIOUS)"

hireme() { (cd "$WORK" && "$LINK/bin/python" -I -m hireme --data-dir "$DATA" "$@"); }

if launchctl print "gui/$(id -u)/$DASHBOARD_LABEL" >/dev/null 2>&1; then
  launchctl kickstart -k "gui/$(id -u)/$DASHBOARD_LABEL"
  echo "Dashboard restarted"
fi

STAGE="$("$LINK/bin/python" -I -c 'import json,sqlite3,sys
db=sqlite3.connect("file:"+sys.argv[1]+"?mode=ro",uri=True)
row=db.execute("SELECT value FROM settings_extension").fetchone()
print(json.loads(row[0]).get("rollout_stage","manual") if row else "manual")' "$DATA/ledger.sqlite3")"
if [ "$STAGE" != "manual" ]; then
  hireme rollout "$STAGE" >/dev/null
  echo "Rollout '$STAGE' recommissioned for $INSTALLED"
fi

hireme schedule install
hireme schedule status
cat > "$TARGET/.deployment.json" <<JSON
{"name":"$NAME","source":"$SOURCE_ID","code_fingerprint":"$INSTALLED","previous":"$PREVIOUS","deployed_at":"$(date -u +%Y-%m-%dT%H:%M:%SZ)"}
JSON
echo "Deployed $NAME. Roll back with: ln -sfn '$PREVIOUS' '$LINK' and rerun the rollout + schedule install."

# Each snapshot is a full virtualenv (~330 MB). Keep only the active runtime
# and the one it replaced, so rollback stays one command and old builds never
# accumulate. KEEP_RUNTIMES=N keeps the N most recent instead (minimum 2).
KEEP="${KEEP_RUNTIMES:-2}"; [ "$KEEP" -ge 2 ] 2>/dev/null || KEEP=2
pruned=0
while IFS= read -r old; do
  [ -n "$old" ] || continue
  resolved="$(cd "$old" && pwd -P)"
  [ "$resolved" = "$TARGET" ] || [ "$resolved" = "$PREVIOUS" ] && continue
  if pgrep -f -- "$resolved/bin/python" >/dev/null; then continue; fi
  rm -rf "$old"; pruned=$((pruned+1))
done < <(ls -1dt "$BASE"/runtimes/*/ 2>/dev/null | sed 's:/$::' | tail -n +$((KEEP+1)))
[ "$pruned" -eq 0 ] || echo "Pruned $pruned old runtime snapshot(s); kept $KEEP"
