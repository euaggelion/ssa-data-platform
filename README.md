# Plateforme SSA

Chaque jour, le programme collecte Space-Track et DISCOS, met à jour une base
SQLite et écrit un tableau de bord autonome (`index.html`).

![Aperçu du tableau de bord, données simulées](docs/apercu-donnees-simulees.png)

## Mise en route

1. Comptes gratuits : [Space-Track](https://www.space-track.org/auth/createAccount) et
   [DISCOSweb](https://discosweb.esoc.esa.int) (créer ensuite un jeton d'API).
2. Variables d'environnement, jamais dans le code :

   | Variable | Contenu |
   |---|---|
   | `SPACETRACK_USER` | identifiant Space-Track |
   | `SPACETRACK_PASSWORD` | mot de passe Space-Track |
   | `DISCOS_TOKEN` | jeton d'API DISCOSweb |
   | `SSA_DATA_DIR` | dossier des données (facultatif, `./data` par défaut) |

3. `pip install -r requirements.txt`, puis `python -m ssa daily`.

`python -m ssa report` refait la page sans accès réseau.

## Installation sur un serveur (Debian ou Ubuntu)

    git clone https://github.com/euaggelion/ssa-data-platform.git && cd ssa-data-platform
    sudo deploy/install.sh
    sudo nano /etc/ssa-platform.env          # les trois identifiants
    sudo systemctl start ssa.service         # première collecte
    journalctl -u ssa.service -f             # suivi (dans un autre terminal)

Mettre le mot de passe entre apostrophes dans ce fichier s'il contient des caractères spéciaux.
Mise à jour : `git pull && sudo deploy/install.sh`, sans toucher aux identifiants ni aux données.

- Collecte chaque jour à 17:43 UTC, avec jusqu'à 10 minutes de décalage (Space-Track demande
  d'attendre 17:00 UTC pour le SATCAT). Un jour manqué, serveur éteint, est rattrapé au démarrage.
- Prochaine exécution : `systemctl list-timers ssa.timer`. Échec : `systemctl status ssa.service`.
- Base et page dans `/var/lib/ssa`, 14 sauvegardes quotidiennes dans `/var/lib/ssa/backups`.
  Elles sont sur le même disque : les copier aussi ailleurs.

`install.sh` n'ouvre aucun port et ne publie rien. Pour consulter la page depuis son poste :

    ssh UTILISATEUR@SERVEUR sudo cat /var/lib/ssa/index.html > situation.html

### Mise en ligne, avec mot de passe

    sudo deploy/install-web.sh ADRESSE       # par exemple situation.exemple.fr

- L'adresse doit mener au serveur, et les ports 80 et 443 être ouverts. Le script demande le mot
  de passe, installe [Caddy](https://caddyserver.com) et obtient le certificat HTTPS. L'identifiant est
  `ssa`, sauf si un autre est donné après l'adresse.
- Seule la page est servie, depuis `/var/lib/ssa-web`, où elle est recopiée après chaque collecte.
  Caddy n'a pas accès à la base ni aux sauvegardes.
- Relancer le script pour changer de mot de passe ou d'adresse. Il remplace `/etc/caddy/Caddyfile` ;
  un fichier antérieur est gardé sous `Caddyfile.avant-ssa`.
- Retirer la page du web : `sudo systemctl disable --now caddy`.

## Ce qui est collecté

| Source | Donnée | Intervalle minimal imposé |
|---|---|---|
| Space-Track `satcat` | catalogue, lancements, rentrées | 20 h |
| Space-Track `gp` | orbites de moins de 10 jours | 1 h |
| Space-Track `tip` | prévisions de rentrée | 1 h |
| Space-Track `cdm_public` | conjonctions publiques | 8 h |
| DISCOS `objects` | masse, forme, section | fiche relue après 90 jours |

Les intervalles protègent le compte Space-Track, qui peut être suspendu en cas d'abus.
La première collecte DISCOS est longue (débit limité par l'ESA) ; elle reprend où elle
s'était arrêtée si le plafond `DISCOS_MAX_REQUESTS` (400) est atteint.

Si une source échoue, la page garde ses dernières données valides, affiche l'échec, et le
programme sort avec le code 1.

## Limites

- Les régimes sont définis par apogée et périgée : LEO apogée ≤ 2 000 km ; GEO entre
  35 286 et 36 286 km ; MEO entre 2 000 et 35 286 km ; le reste est « Elliptique et autres ».
- Space-Track demande de citer la source en cas de redistribution. Vérifier les conditions
  de DISCOSweb avant de diffuser ses données hors de votre usage.

## Tests

`pip install pytest`, puis `python -m pytest` (faux serveurs locaux, données inventées, aucun accès réseau).
