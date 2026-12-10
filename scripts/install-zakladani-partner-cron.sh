#!/bin/bash
# Týdenní zakládání skladem z !Import / PARTNER PL. Idempotentní.
# Použití: ./scripts/install-zakladani-partner-cron.sh
#          STAGING=1 ./scripts/install-zakladani-partner-cron.sh
#
# Cron se instaluje až po úspěšném dry-run na VPS.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SSH_KEY="${SSH_KEY:-$REPO_ROOT/.ssh/webmajak_vps/mobilmajak_vps_ed25519}"
TARGET="${STAGING_SSH:-root@194.182.87.138}"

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

scp -i "$SSH_KEY" -o StrictHostKeyChecking=accept-new \
  "$REPO_ROOT/scripts/symplio-poznamka-fix/zakladani-partner-tyden.js" \
  "${TARGET}:/opt/scripts/symplio-pokladna-historie/zakladani-partner-tyden.js"

ssh -i "$SSH_KEY" -o StrictHostKeyChecking=accept-new "$TARGET" bash -s <<EOF
set -euo pipefail
APP_PATH="$APP_PATH"
mkdir -p "\$APP_PATH/logs"
chown webmajak:webmajak "\$APP_PATH/logs"

MARKER="# mobilmajak-zakladani-partner-${LABEL}"
TMP=/tmp/webmajak-crontab-zakladani-partner-${LABEL}.tmp

sudo -u webmajak crontab -l 2>/dev/null | grep -v "\$MARKER" | grep -v 'zakladani_partner_tyden' > "\$TMP" || true

cat >> "\$TMP" <<CRON

\$MARKER
15 0 * * 0 /bin/bash -lc 'cd \$APP_PATH && source venv/bin/activate && export DJANGO_SETTINGS_MODULE=webapp.settings_production && export SYMPLIO_ZAKLADANI_JS=/opt/scripts/symplio-pokladna-historie/zakladani-partner-tyden.js && export SYMPLIO_SCRIPTS_DIR=/opt/scripts/symplio-shared && export SYMPLIO_SECRETS_FILE=/home/webmajak/secrets/mobilmajak-symplio.json && export HEADLESS=0 && export CHROME_BIN=/usr/bin/google-chrome && python manage.py zakladani_partner_tyden --zapis >> logs/zakladani-partner.log 2>&1'
CRON

sudo -u webmajak crontab "\$TMP"
rm -f "\$TMP"

echo "=== webmajak crontab (zakladani partner ${LABEL}) ==="
sudo -u webmajak crontab -l | grep -E 'zakladani_partner_tyden|mobilmajak-zakladani-partner' || true
EOF

echo "Cron zakládání PARTNER PL nastaven (${LABEL}, neděle 0:15)."
