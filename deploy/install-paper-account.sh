#!/usr/bin/env bash
# Installs or updates the paper account on a Debian or Ubuntu server.
#   sudo bash deploy/install-paper-account.sh
# Running it again updates the code from GitHub and keeps the account.
set -euo pipefail

REPO=${REPO:-https://github.com/wgswkhctp2-boop/Trading}
BRANCH=${BRANCH:-main}
CODE=/opt/trading
VENV=/opt/paper-venv

[ "$(id -u)" = 0 ] || { echo "Run it with sudo." >&2; exit 1; }

apt-get update -q
apt-get install -yq git python3 python3-venv
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
  echo "Python 3.11 or newer is needed (Debian 12, Ubuntu 24.04 or newer)." >&2
  exit 1
}

id paper >/dev/null 2>&1 || useradd --system --shell /usr/sbin/nologin paper

if [ -d "$CODE/.git" ]; then
  git -C "$CODE" fetch -q --depth 1 origin "$BRANCH"
  git -C "$CODE" checkout -q --detach FETCH_HEAD
else
  git clone -q --depth 1 --branch "$BRANCH" "$REPO" "$CODE"
fi
[ -x "$VENV/bin/pip" ] || python3 -m venv --clear "$VENV"
"$VENV/bin/pip" install -q --disable-pip-version-check \
  -r "$CODE/artifacts/trading-intelligence/backend/requirements.txt"

install -m 644 "$CODE/deploy/paper-account.service" /etc/systemd/system/paper-account.service
systemctl daemon-reload
systemctl enable -q paper-account
systemctl restart paper-account

echo "Installed. Log:    sudo journalctl -u paper-account -n 20"
echo "           Status: systemctl status paper-account"
