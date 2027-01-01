#!/usr/bin/env bash
# Installs or updates the agent pair on a Debian or Ubuntu server, next to the paper account.
#   sudo bash deploy/install-agents.sh
# It adds two commands: `sudo agents-key` saves the AI key, `agents` runs the pair.
# Running it again updates the code and keeps the key and every strategy the agents saved.
set -euo pipefail

REPO=${REPO:-https://github.com/wgswkhctp2-boop/Trading}
BRANCH=${BRANCH:-pattern-research}
CODE=/opt/trading-research
VENV=/opt/research-venv
BACKEND=$CODE/artifacts/trading-intelligence/backend

[ "$(id -u)" = 0 ] || { echo "Run it with sudo." >&2; exit 1; }

apt-get update -q
apt-get install -yq git python3 python3-venv
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
  echo "Python 3.11 or newer is needed (Debian 12, Ubuntu 24.04 or newer)." >&2
  exit 1
}

id research >/dev/null 2>&1 || useradd --system --shell /usr/sbin/nologin research

if [ -d "$CODE/.git" ]; then
  git -C "$CODE" fetch -q --depth 1 origin "$BRANCH"
  git -C "$CODE" checkout -q --detach FETCH_HEAD
else
  git clone -q --depth 1 --branch "$BRANCH" "$REPO" "$CODE"
fi
[ -x "$VENV/bin/pip" ] || python3 -m venv --clear "$VENV"
"$VENV/bin/pip" install -q --disable-pip-version-check \
  -r "$BACKEND/requirements.txt" 'numpy>=2.0,<3.0' 'pandas>=2.2,<4.0'

# The agents run as their own user, which can write only where they save their work.
install -d -o research -g research "$BACKEND/data" "$BACKEND/research_logs"
chown -R research:research "$BACKEND/app/research/setups"

# Room for a test on a server with 1 GB of memory.
if [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 1500000 ] && [ ! -e /swapfile ] &&
  [ -z "$(swapon --noheadings 2>/dev/null)" ]; then
  if fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null &&
    swapon /swapfile; then
    echo '/swapfile none swap sw 0 0' >>/etc/fstab
  else
    rm -f /swapfile
    echo "No swap added; a test may run out of memory." >&2
  fi
fi

cat >/usr/local/bin/agents <<EOF
#!/bin/sh
# Low priority, so the paper account always goes first.
cd $BACKEND && exec sudo -u research nice -n 15 env PYTHONDONTWRITEBYTECODE=1 \\
  $VENV/bin/python -m app.research.agent_pair "\$@"
EOF
cat >/usr/local/bin/agents-key <<EOF
#!/bin/sh
exec $VENV/bin/python $CODE/deploy/agents-key.py $BACKEND/.env
EOF
chmod 755 /usr/local/bin/agents /usr/local/bin/agents-key

echo "Installed. Save the key with: sudo agents-key"
