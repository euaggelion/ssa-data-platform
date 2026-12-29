#!/usr/bin/env bash
# Met le tableau de bord en ligne, en HTTPS et derrière un mot de passe.
#   sudo deploy/install-web.sh ADRESSE [IDENTIFIANT]     (identifiant par défaut : ssa)
# À lancer après deploy/install.sh. Relancer pour changer d'adresse ou de mot de passe.
set -euo pipefail
die() { echo "$*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "À lancer avec sudo."
SITE="${1:-}"
LOGIN="${2:-ssa}"
[[ "$SITE" =~ ^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$ ]] || die "Usage : sudo deploy/install-web.sh ADRESSE [IDENTIFIANT], par exemple situation.exemple.fr"
[[ "$LOGIN" =~ ^[A-Za-z0-9._-]+$ ]] || die "Identifiant : lettres, chiffres, point, tiret ou souligné."
SRC="$(cd "$(dirname "$0")/.." && pwd)"
WEB=/var/lib/ssa-web
CADDYFILE=/etc/caddy/Caddyfile
MARK="# Écrit par deploy/install-web.sh"
[ -f /etc/systemd/system/ssa.service ] || die "Lancer d'abord : sudo deploy/install.sh"

# Le mot de passe n'est ni affiché, ni passé en argument, ni écrit : seule son empreinte est gardée.
read -rsp "Mot de passe de la page (12 caractères au moins) : " PASS; echo
[ "${#PASS}" -ge 12 ] || die "Trop court : 12 caractères au moins."
[ "$(printf %s "$PASS" | wc -c)" -le 72 ] || die "Trop long : 72 octets au plus."
read -rsp "Le même, une seconde fois : " AGAIN; echo
[ "$PASS" = "$AGAIN" ] || die "Les deux saisies diffèrent. Rien n'a été modifié."
echo "Adresse e-mail pour les certificats, facultative (Entrée pour passer)."
read -rp "Elle est transmise à Let's Encrypt et permet un second fournisseur, ZeroSSL : " MAIL
[[ -z "$MAIL" || "$MAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$ ]] || die "Adresse e-mail non reconnue."

# Dépôt officiel de Caddy, tenu à jour par apt (https://caddyserver.com/docs/install)
apt-get update -q
apt-get install -y -q ca-certificates curl gnupg
KEY=/usr/share/keyrings/caddy-stable-archive-keyring.gpg
LIST=/etc/apt/sources.list.d/caddy-stable.list
curl -1fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o "$KEY"
curl -1fsSL https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt -o "$LIST"
chmod 644 "$KEY" "$LIST"
apt-get update -q
apt-get install -y -q caddy

HASH="$(printf '%s\n' "$PASS" | caddy hash-password --algorithm bcrypt)"
unset PASS AGAIN
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cat > "$TMP/Caddyfile" <<EOF
$MARK, qui le remplace à chaque lancement.
{
	${MAIL:+email $MAIL}
}

$SITE {
	basic_auth {
		$LOGIN $HASH
	}
	header {
		Cache-Control "private, no-cache"
		Strict-Transport-Security "max-age=31536000"
		X-Content-Type-Options nosniff
		X-Frame-Options DENY
		X-Robots-Tag noindex
		Referrer-Policy no-referrer
	}
	encode
	# Seule la page est servie ; toute autre adresse répond 404.
	@page path / /index.html
	handle @page {
		root * $WEB
		rewrite * /index.html
		file_server
	}
	handle {
		respond 404
	}
}
EOF
caddy validate --config "$TMP/Caddyfile" --adapter caddyfile >"$TMP/log" 2>&1 || { cat "$TMP/log" >&2; die "Configuration refusée par Caddy. Rien n'a été mis en ligne."; }

# Dossier distinct : ssa y écrit, caddy y lit (groupe hérité), personne d'autre n'y accède.
install -d -o ssa -g caddy -m 2750 "$WEB"
[ ! -f /var/lib/ssa/index.html ] || install -o ssa -g caddy -m 640 /var/lib/ssa/index.html "$WEB/index.html"
install -D -m 644 "$SRC/deploy/ssa-web.conf" /etc/systemd/system/ssa.service.d/web.conf
systemctl daemon-reload

if [ -f "$CADDYFILE" ] && ! grep -qF "$MARK" "$CADDYFILE"; then
  cp -p "$CADDYFILE" "$CADDYFILE.avant-ssa"
fi
install -o root -g caddy -m 640 "$TMP/Caddyfile" "$CADDYFILE"

if command -v ufw >/dev/null && [[ "$(LC_ALL=C ufw status)" == *"Status: active"* ]]; then
  ufw allow 80/tcp
  ufw allow 443/tcp
fi
systemctl enable caddy
systemctl restart caddy || die "Caddy ne démarre pas. Voir : sudo journalctl -u caddy -n 50 --no-pager"

echo "Demande du certificat HTTPS, deux minutes au plus…"
for _ in $(seq 24); do
  # 401 en HTTPS valide : le certificat est bon et le mot de passe est exigé
  if [ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' "https://$SITE/" || true)" = 401 ]; then
    echo "En ligne : https://$SITE (identifiant : $LOGIN)"
    [ -f "$WEB/index.html" ] || echo "La page apparaîtra après la première collecte : sudo systemctl start ssa.service"
    exit 0
  fi
  sleep 5
done
die "Pas encore de réponse en HTTPS. Vérifier que les ports 80 et 443 sont ouverts et que $SITE mène à ce serveur, puis lire : sudo journalctl -u caddy -n 50 --no-pager"
