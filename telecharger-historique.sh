#!/usr/bin/env bash
# Télécharge X historiques TLE (les objets sans TLE ne comptent pas) : ./telecharger-historique.sh 50
# Le rythme des requêtes (une toutes les 18 s au plus) est imposé par ssa/collecte/history.py.
set -euo pipefail
cd "$(dirname "$0")"
if [[ $# -ne 1 || ! $1 =~ ^[1-9][0-9]*$ ]]; then
  echo "Usage : $0 NOMBRE_DE_SATELLITES" >&2
  exit 2
fi
docker compose build -q ssa
exec docker compose run --rm ssa history --count "$1"
