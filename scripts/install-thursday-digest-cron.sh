#!/bin/bash
# Čtvrteční Slack přehled (audit kategorií + nezařazené náklady) – cron na VPS.
# Každý čtvrtek v 9:00. Cron uživatele webmajak musí být v Europe/Prague.
# Použití: ./scripts/install-thursday-digest-cron.sh
#          STAGING=1 ./scripts/install-thursday-digest-cron.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SSH_KEY="${SSH_KEY:-$REPO_ROOT/.ssh/webmajak_vps/mobilmajak_vps_ed25519}"
TARGET="${PRODUCTION_SSH:-root@194.182.87.138}"

if [ "${STAGING:-0}" = "1" ]; then
  APP_PATH="${STAGING_PATH:-/home/webmajak/staging}"
  LABEL="staging"
else
  APP_PATH="${PRODUCTION_PATH:-/home/webmajak/webapp}"
  LABEL="production"
fi

if [ ! -f "$SSH_KEY" ]; then
  echo "SSH key not found: $SSH_KEY"
  exit 1
fi

ssh -i "$SSH_KEY" -o StrictHostKeyChecking=accept-new "$TARGET" bash -s <<EOF
set -euo pipefail
APP_PATH="$APP_PATH"
mkdir -p "\$APP_PATH/logs"
chown webmajak:webmajak "\$APP_PATH/logs"

MARKER="# mobilmajak-thursday-slack-digest-${LABEL}"
TMP=/tmp/webmajak-crontab-thursday-digest-${LABEL}.tmp

sudo -u webmajak crontab -l 2>/dev/null \
  | grep -v "\$MARKER" \
  | grep -v 'send_thursday_slack_digest' \
  > "\$TMP" || true

cat >> "\$TMP" <<CRON

\$MARKER
0 9 * * 4 /bin/bash -lc 'cd \$APP_PATH && source venv/bin/activate && export DJANGO_SETTINGS_MODULE=webapp.settings_production && python manage.py send_thursday_slack_digest >> logs/thursday-slack-digest.log 2>&1'
CRON

sudo -u webmajak crontab "\$TMP"
rm -f "\$TMP"

echo "=== webmajak crontab (thursday slack digest ${LABEL}) ==="
sudo -u webmajak crontab -l | grep -E 'send_thursday_slack_digest|mobilmajak-thursday-slack' || true
EOF

echo "Cron pro čtvrteční Slack přehled nastaven (${LABEL}): čtvrtek 9:00."
