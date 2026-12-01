#!/usr/bin/env bash
# Deploy the pushed commit of this checkout to a Raspberry Pi worker over SSH.
#
#   HIREME_PI_HOST=user@host scripts/deploy_pi.sh
#
# The Pi runs the checkout and systemd user units described in docs/pi.md.
# This script refuses while a worker run is active, pauses so the timer cannot
# start a run mid-update, fast-forwards the Pi checkout to this exact commit,
# reinstalls, restarts the dashboard, recommissions the saved rollout stage,
# verifies the Pi's code fingerprint matches this checkout and restores the
# previous paused/live state. Run the full test suite before deploying.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${HIREME_PI_HOST:?Set HIREME_PI_HOST=user@host}"
CHECKOUT="${HIREME_PI_CHECKOUT:-please-hire-me}"

cd "$REPO"
[ -z "$(git status --porcelain -- hireme requirements setup.sh pyproject.toml)" ] || {
  echo "Commit the application changes first; the Pi deploys a pushed commit." >&2; exit 1; }
SHA="$(git rev-parse HEAD)"
git fetch --quiet origin
git merge-base --is-ancestor "$SHA" origin/main || {
  echo "$SHA is not on origin/main; merge it before deploying." >&2; exit 1; }
EXPECTED="$(.venv/bin/python -I -c 'import sys;sys.path.insert(0,".");from hireme.rollout import code_fingerprint;print(code_fingerprint())')"

ssh -o BatchMode=yes "$HOST" bash -s -- "$CHECKOUT" "$SHA" "$EXPECTED" <<'REMOTE'
set -euo pipefail
CHECKOUT="$1"; SHA="$2"; EXPECTED="$3"
cd "$HOME/$CHECKOUT"
active() { case "$(systemctl --user is-active please-hire-me-worker.service || true)" in active|activating|deactivating) return 0;; esac; return 1; }
hireme() { .venv/bin/python -m hireme "$@"; }

if active; then echo "A worker run is in progress; deploy after it finishes." >&2; exit 1; fi
WAS_LIVE="$(hireme status | .venv/bin/python -I -c 'import json,sys;print(json.load(sys.stdin)["settings"].get("live_enabled") is True)')"
hireme pause >/dev/null
# A run that started before the pause exits at its next checkpoint.
for _ in $(seq 1 60); do active || break; sleep 5; done
if active; then echo "The worker did not stop; left paused." >&2; exit 1; fi

git fetch --quiet origin
git merge --ff-only --quiet "$SHA"
HIREME_PI=1 ./setup.sh --install-only >"$HOME/hireme-setup.log" 2>&1 || {
  echo "Install failed; left paused. See ~/hireme-setup.log" >&2; exit 1; }
systemctl --user restart please-hire-me-dashboard.service

ACTUAL="$(.venv/bin/python -I -c 'from hireme.rollout import code_fingerprint;print(code_fingerprint())')"
[ "$ACTUAL" = "$EXPECTED" ] || { echo "Installed code does not match this checkout; left paused." >&2; exit 1; }
STAGE="$(hireme status | .venv/bin/python -I -c 'import json,sys;print(json.load(sys.stdin)["settings"].get("rollout_stage") or "manual")')"
if [ "$STAGE" != "manual" ]; then hireme rollout "$STAGE" >/dev/null; echo "Rollout '$STAGE' recommissioned"; fi
hireme schedule status
if [ "$WAS_LIVE" = "True" ]; then hireme resume >/dev/null; echo "Resumed"; else echo "Left paused (was paused)"; fi
echo "Deployed $(git rev-parse --short HEAD) to $(hostname)"
REMOTE
