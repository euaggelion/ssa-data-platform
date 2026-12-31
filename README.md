# Plateforme SSA

Quatre services collectent Space-Track et DISCOS :

| Service | Commande | Fréquence | Rôle |
|---|---|---|---|
| quotidien | `daily` | 1 fois par jour | Space-Track et DISCOS vers la base SQLite, puis tableau de bord (`index.html`) |
| DISCOS | `discos` | à la demande (inclus dans `daily`) | fiches des objets et fragmentations |
| TLE | `gp` | chaque heure | TLE du moment, ajoutés aux fichiers `tle/gp_<NORAD>.txt` |
| historique | `history` | à la demande | quelques séries TLE depuis les années 1960, dans les mêmes fichiers |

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
   | `HISTORY_MAX_REQUESTS` | requêtes par exécution de `history` (facultatif, 10 par défaut) |
   | `HISTORY_SATELLITES` | numéros NORAD à traiter en premier par `history` (facultatif) |

3. `pip install -r requirements.txt`, puis `python -m ssa daily`.

`python -m ssa report` refait la page sans accès réseau.

## En local avec Docker

    cp .env.example .env                     # puis y mettre les trois identifiants
    mkdir -p data                            # à créer soi-même, sinon Docker le crée en root
    docker compose build                     # à refaire après chaque changement du code
    docker compose run --rm tests            # tests, sans réseau ni identifiants
    docker compose run --rm ssa              # collecte, puis page dans data/index.html
    docker compose run --rm ssa discos       # DISCOS seul, sans requête Space-Track
    docker compose run --rm ssa report       # page seule, sans réseau (ou « backup »)
    docker compose up -d gp                  # TLE chaque heure, en continu
    docker compose logs -f gp                # suivi ; arrêt : docker compose stop gp
    docker compose run --rm ssa history      # la suite des séries historiques
    docker compose run --rm ssa history 8820 25544    # ou des satellites précis
    ./telecharger-historique.sh 50                    # l'historique des 50 prochains satellites
    docker compose run --rm ssa history --list        # historiques déjà téléchargés

Seul `gp` tourne en continu ; il redémarre avec Docker. Les autres s'arrêtent une fois finis.

Les intervalles minimaux sont mémorisés dans `data/ssa.sqlite`. Ne pas supprimer cette base
pour relancer une collecte, et ne pas collecter en même temps en local et sur le serveur avec
le même compte : chacun ignore les requêtes de l'autre, et Space-Track peut suspendre le compte.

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
- TLE chaque heure, à une minute fixe entre :07 et :22 (`ssa-gp.timer`).
- Historique, à la demande : `sudo systemctl start ssa-history.service`. Pour choisir les
  satellites, renseigner `HISTORY_SATELLITES` dans `/etc/ssa-platform.env`.
- Prochaines exécutions : `systemctl list-timers 'ssa*'`. Échec : `systemctl status ssa.service`
  (ou `ssa-gp.service`, `ssa-history.service`).
- Base et page dans `/var/lib/ssa`, 14 sauvegardes quotidiennes dans `/var/lib/ssa/backups`.
  Elles sont sur le même disque et ne contiennent pas les fichiers TLE : copier aussi ailleurs
  `backups` et `tle`.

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
| Space-Track `gp` | orbites et TLE de moins de 10 jours | 54 min (service horaire) |
| Space-Track `gp_history` | TLE historiques | une seule fois par satellite |
| Space-Track `tip` | prévisions de rentrée | 1 h |
| Space-Track `cdm_public` | conjonctions publiques | 8 h |
| DISCOS `objects` | fiche de chaque objet : dimensions, masse, mission… | relue après 90 jours en orbite, une seule fois si rentré |
| DISCOS `fragmentations` | explosions, collisions et autres fragmentations | 20 h |

Les intervalles protègent le compte Space-Track, qui peut être suspendu en cas d'abus.
La première collecte DISCOS est longue (débit limité par l'ESA) ; elle reprend où elle
s'était arrêtée si le plafond `DISCOS_MAX_REQUESTS` (400) est atteint.

Si une source échoue, la page garde ses dernières données valides, affiche l'échec, et le
programme sort avec le code 1.

## Tableau de bord

`index.html` s'ouvre directement dans un navigateur, sans serveur. Onglets :

1. **Situation générale** : objets catalogués, actifs et non actifs en LEO, MEO, GTO et GEO, densité
   selon l'altitude, inclinaison selon le demi-grand axe (toutes les orbites, puis LEO).
2. **Derniers objets catalogués** : 200 derniers, ou 50 derniers d'un pays au choix.
3. **Lancements et rentrées** : 20 derniers lancements, rentrées annoncées (TIP) et estimées à
   90 jours (DISCOS).
4. **GEO** : inclinaison et dérive de chaque objet GEO selon sa longitude, avec filtre par pays et liste.
5. **Compléments** : masses, conjonctions, rentrées récentes, pays, évolution.

## Comment les données sont stockées

    Space-Track, DISCOS ──> programme ──> ssa.sqlite ──> index.html
                                    └──> tle/gp_<NORAD>.txt

Les TLE sont conservés dans des fichiers texte. Pour le reste, les réponses sont lues en mémoire
et seuls les champs utiles sont enregistrés en base.

Le dossier de données (`./data` en local, `/var/lib/ssa` sur le serveur) contient :

| Fichier | Contenu |
|---|---|
| `ssa.sqlite` | la base SQL, dans un seul fichier, sans serveur de base de données |
| `index.html` | le tableau de bord, recalculé depuis la base et refaisable avec `report` |
| `tle/` | un fichier par satellite, par exemple `gp_8820.txt` |
| `backups/` | copies de la base (`ssa-AAAA-MM-JJ.sqlite`) : automatiques sur le serveur, avec `backup` en local |

Tables de la base (schéma dans [`ssa/db.py`](ssa/db.py)) :

| Table | Une ligne par | Source | Conservation |
|---|---|---|---|
| `objects` | objet (numéro NORAD) | `satcat`, orbite précisée par `gp` | mise à jour sur place, jamais supprimée |
| `discos` | objet (`satno` = numéro NORAD) | DISCOS `objects` | fiche remplacée à chaque relecture |
| `fragmentations` | événement | DISCOS `fragmentations` | liste entière remplacée à chaque collecte |
| `fragmentation_objects` | objet lié à un événement | DISCOS `fragmentations` | idem |
| `geo` | objet GEO | calculée depuis les TLE | recalculée après chaque collecte et par `report` |
| `tip` | objet dont la rentrée est prévue | `tip` | dernier message seulement |
| `cdm` | message de conjonction | `cdm_public` | supprimée 30 jours après le rapprochement |
| `snapshots` | jour et indicateur | calculée | totaux du jour (nombre d'objets, masse, types), sans limite |
| `fetch_log` | tentative de collecte | programme | sans limite ; sert à respecter les intervalles minimaux |
| `history` | satellite dont l'historique est commencé | programme | sans limite ; évite de redemander une série |
| `state` | clé | programme | position de reprise DISCOS |

- La base ne contient que la dernière orbite connue ; l'évolution se lit dans les fichiers TLE.
- Un objet rentré reste dans `objects`, avec sa date dans `decay` ; `decay` vide signifie en orbite.
- Chaque classe Space-Track est enregistrée en une transaction : en cas d'échec, ses données
  précédentes restent intactes.

### Catalogue, fiches et fragmentations

- `objects` reprend tous les champs du SATCAT, sauf ceux qui font double emploi (`OBJECT_NAME`,
  `OBJECT_ID`, `OBJECT_NUMBER`, `CURRENT`). `first_seen` est le jour d'arrivée dans cette base et
  `updated` celui de la dernière mise à jour par le SATCAT. Pour les objets en orbite, `gp` met
  ensuite à jour période, inclinaison, apogée et périgée.
- `discos` reprend tous les attributs de la fiche DISCOS : dimensions en mètres, sections en m²,
  masse en kg. Une ligne sans `discos_id` signale un objet absent de DISCOS. Les objets que DISCOS
  connaît sans numéro NORAD ne sont pas enregistrés.
- `fragmentations` contient date, type, position si elle est connue et commentaire. Les objets liés
  par DISCOS à l'événement sont dans `fragmentation_objects` ; ce n'est pas la liste des débris.
- `geo` donne la longitude moyenne (degrés, positive vers l'est) à la date `computed`, l'inclinaison
  et la dérive (`drift`, degrés par jour, positive vers l'est). C'est le centre de l'oscillation
  quotidienne, extrapolé depuis le dernier TLE (`tle_epoch`) : une manœuvre plus récente est ignorée.
  Les objets GEO sans TLE de moins de 30 jours n'y figurent pas.
- Une base plus ancienne est complétée automatiquement au premier lancement. Les nouveaux champs
  se remplissent aux collectes suivantes.

### Fichiers TLE

Chaque fichier contient les TLE collectés du satellite, du plus ancien au plus récent : deux lignes
par TLE, sans ligne de nom. `history` y met le passé ; `gp` et `daily` y ajoutent ensuite les
nouveaux TLE.

- Un TLE déjà présent à l'identique n'est pas ajouté. En revanche, Space-Track publie parfois la
  même orbite deux fois, avec un format ou un arrondi différent (environ 5 % des TLE des satellites
  118 et 8820). Les deux versions sont conservées telles quelles : à filtrer lors de l'analyse.
- `gp` donne le dernier TLE de chaque satellite au moment de la collecte. Un TLE remplacé en moins
  d'une heure, ou publié pendant un arrêt du service, manque dans le fichier.
- `history` prend d'abord les satellites demandés, puis le catalogue par numéro NORAD croissant.
  Une série trop longue pour le serveur est découpée par périodes et reprise à l'exécution suivante.
- `./telecharger-historique.sh X` (ou `history --count X`) télécharge X séries dans cet ordre. Un objet
  sans aucun TLE (Spoutnik 1, par exemple) est noté « sans TLE », ne compte pas dans X et n'est plus
  redemandé. Pour
  protéger le compte, les requêtes `gp_history` sont espacées d'au moins 18 s et limitées à 200 par
  heure, même d'une exécution à l'autre (Space-Track : moins de 30 par minute et de 300 par heure).
  Compter donc au moins 30 min pour 100 satellites. Ctrl+C interrompt sans rien perdre, la collecte
  horaire continue pendant ce temps, et trois échecs de suite arrêtent tout.
- La table `history` garde la trace de chaque satellite traité : état (complet, partiel, sans TLE), date
  jusqu'à laquelle l'historique est acquis, nombre de TLE ajoutés, dernier téléchargement.
  `history --list` l'affiche sans accès réseau.
- Une série complète n'est jamais redemandée, comme l'exige Space-Track. Ne pas supprimer
  `ssa.sqlite` ni les fichiers `tle/` : les séries seraient à télécharger de nouveau.
- Pas de TLE au-delà du numéro NORAD 339999 : le format ne le permet pas. De 100000 à 339999, le
  numéro est codé avec une lettre dans les lignes (`A0000`), mais pas dans le nom du fichier.

Pour l'historique de tout le catalogue, `history` serait trop lent : Space-Track propose des
archives ZIP annuelles, à partir de sa page de documentation. Leur import n'est pas prévu ici.

### Interroger la base

Pour interroger la base (`sudo apt install sqlite3`), par exemple les objets en orbite les plus lourds :

    sqlite3 -readonly data/ssa.sqlite "SELECT o.norad, o.name, d.mass FROM objects o
      JOIN discos d ON d.satno = o.norad WHERE o.decay IS NULL ORDER BY d.mass DESC LIMIT 10"

Ou les fragmentations les plus récentes, avec les objets concernés :

    sqlite3 -readonly data/ssa.sqlite "SELECT f.epoch, f.event_type, o.satno, o.name
      FROM fragmentations f LEFT JOIN fragmentation_objects o ON o.fragmentation_id = f.id
      ORDER BY f.epoch DESC LIMIT 10"

## Limites

- Les régimes sont définis par apogée et périgée : LEO apogée ≤ 2 000 km ; GEO entre
  35 286 et 36 286 km ; MEO entre 2 000 et 35 286 km ; GTO périgée < 2 000 km, apogée de 32 000 à
  40 000 km et inclinaison ≤ 55° (au-delà, orbites de type Molnia) ; le reste est « Autres orbites ».
- « Actif » suit le statut de DISCOS. Tout le reste est « non actif » : satellites hors service ou
  de statut inconnu, étages, débris.
- La densité est une moyenne par tranche d'altitude, sur toute la sphère : elle ignore les
  concentrations par latitude. Un objet en orbite elliptique est réparti entre les tranches qu'il
  traverse, selon le temps qu'il y passe.
- Les rentrées estimées par DISCOS sont grossières ; seuls les messages TIP donnent une incertitude.
- Space-Track demande de citer la source en cas de redistribution. Vérifier les conditions
  de DISCOSweb avant de diffuser ses données hors de votre usage.

## Organisation du code

| Emplacement | Rôle |
|---|---|
| `ssa/collecte/` | interroge les sources et enregistre : `spacetrack.py` (catalogue, TLE, rentrées, conjonctions), `history.py` (TLE historiques), `discos.py` (fiches, fragmentations) |
| `ssa/transformation/` | calcule à partir des données collectées, sans réseau : `orbites.py` (régimes, densité), `geo.py` (longitude et dérive GEO), `report.py` et sa page `dashboard.html` |
| `ssa/` | parties communes : commandes (`__main__.py`), configuration, base (`db.py`), fichiers TLE (`tle.py`) |

La transformation n'importe jamais la collecte : les deux ne communiquent que par la base et les
fichiers.

## Tests

`pip install pytest`, puis `python -m pytest` (faux serveurs locaux, données inventées, aucun accès réseau).
