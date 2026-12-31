#!/usr/bin/env bash
# Installe ou met à jour la plateforme sur Debian ou Ubuntu : sudo deploy/install.sh
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "À lancer avec sudo." >&2; exit 1; }
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/ssa-platform
CONF=/etc/ssa-platform.env

if ! python3 -c 'import ensurepip' 2>/dev/null; then
  apt-get update -q && apt-get install -y -q python3 python3-venv
fi
id ssa >/dev/null 2>&1 || useradd --system --home-dir /var/lib/ssa --shell /usr/sbin/nologin ssa

install -d -m 755 "$APP"
rm -rf "$APP/ssa"
cp -r "$SRC/ssa" "$SRC/requirements.txt" "$APP/"
chmod -R u=rwX,go=rX "$APP/ssa" "$APP/requirements.txt"
[ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"

if [ ! -f "$CONF" ]; then
  install -m 600 /dev/null "$CONF"
  printf 'SPACETRACK_USER=\nSPACETRACK_PASSWORD=\nDISCOS_TOKEN=\n' > "$CONF"
fi

install -m 644 "$SRC"/deploy/*.service "$SRC"/deploy/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ssa.timer ssa-gp.timer
echo "Installé. Renseigner $CONF, puis : sudo systemctl start ssa.service"
