# Vélo

Vélo est un outil en ligne de commande, écrit en Python, qui suit le réseau de vélos en libre-service V’Lille à partir de ses données ouvertes au format GBFS. Il permet de :

- consulter l’état du réseau et des stations en temps réel ;
- suivre ses stations favorites et repérer les stations vides, pleines ou hors service ;
- enregistrer des relevés réguliers, puis les analyser ;
- utiliser d’autres réseaux GBFS, tracer des graphiques et exporter une carte.

## Sommaire

- [Installation](#installation)
- [Premier lancement](#premier-lancement)
- [Commandes](#commandes)
- [Configuration](#configuration)
- [Données enregistrées](#données-enregistrées)
- [Choix de conception](#choix-de-conception)
- [Développement et tests](#développement-et-tests)

## Installation

Il faut [Git](https://git-scm.com/downloads) et [uv](https://docs.astral.sh/uv/) 0.13.10 ou plus récent. Le projet utilise Python 3.15, que uv télécharge lui-même s’il est absent.

### 1. Installer uv

Sous Windows, dans PowerShell :

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Sous Linux ou macOS :

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Fermez puis rouvrez le terminal, et vérifiez la version :

```bash
uv --version
```

Si uv était déjà installé dans une version plus ancienne, lancez `uv self update`.

### 2. Récupérer le projet

```bash
git clone https://github.com/renard499/ProjetVeloISEN3.git
cd ProjetVeloISEN3
```

### 3. Installer la commande `velo`

```bash
uv tool install .
```

La commande `velo` est ensuite utilisable depuis n’importe quel dossier :

```bash
velo --help
```

Si le terminal ne trouve pas `velo`, lancez `uv tool update-shell`, puis rouvrez-le.

| Besoin | Commande |
|---|---|
| Mettre à jour, depuis le dossier du projet | `git pull`, puis `uv tool install --reinstall .` |
| Désinstaller | `uv tool uninstall projet-velo-isen3` |
| Essayer sans installer, depuis le dossier du projet | `uv run velo --help` |

## Premier lancement

```bash
velo init
velo status
```

`velo init` crée le fichier de configuration et le dossier de données, affiche leur emplacement, puis télécharge la liste des stations. Sans connexion, les fichiers locaux sont créés quand même et un avertissement invite à lancer `velo refresh` plus tard.

`velo status` affiche ensuite l’état du réseau.

### Essayer l’analyse sans attendre

`history` et `query` ont besoin de relevés. Le dépôt contient un petit jeu de données de test pour les essayer tout de suite, depuis le dossier du projet et après `velo init` :

```bash
velo history --data-folder tests/data
velo query --data-folder tests/data --metric avg_bikes empty_rate --by station
```

La première commande affiche :

```text
                                   Périodes de collecte
╭──────────────┬──────────────────────────┬─────────────────────────┬─────────┬──────────╮
│ Période      │ Début                    │ Fin                     │ Durée   │ Relevés  │
├──────────────┼──────────────────────────┼─────────────────────────┼─────────┼──────────┤
│ Période 1    │ 18/11/2026 08:14:00      │ 18/11/2026 08:16:00     │ 2m      │ 2        │
│ Période 2    │ 19/11/2026 08:14:00      │ 19/11/2026 08:16:00     │ 2m      │ 2        │
╰──────────────┴──────────────────────────┴─────────────────────────┴─────────┴──────────╯
```

## Commandes

| Commande | Rôle |
|---|---|
| [`velo init`](#préparer-loutil) | Créer la configuration et le dossier de données |
| [`velo refresh`](#préparer-loutil) | Mettre à jour la liste des stations |
| [`velo status`](#consulter-le-réseau) | Résumer l’état du réseau |
| [`velo station`](#consulter-le-réseau) | Lister, chercher ou consulter des stations |
| [`velo favorites`](#suivre-ses-favoris) | Gérer ses stations favorites |
| [`velo alerts`](#repérer-les-alertes) | Lister les stations vides, pleines ou hors service |
| [`velo dashboard`](#tableau-de-bord) | Afficher un tableau de bord actualisé |
| [`velo tui`](#interface-interactive) | Ouvrir l’interface interactive |
| [`velo collect`](#enregistrer-des-relevés) | Enregistrer des relevés |
| [`velo history`](#consulter-lhistorique) | Afficher les périodes de collecte |
| [`velo query`](#analyser-les-relevés) | Calculer des statistiques sur les relevés |
| [`velo map`](#exporter-une-carte) | Exporter les stations en GeoJSON |
| [`velo network`](#utiliser-plusieurs-réseaux) | Gérer plusieurs réseaux GBFS |

Ajoutez `--help` à une commande pour voir toutes ses options, par exemple `velo query --help`.

Toutes les commandes, sauf `velo network`, acceptent ces options pour une seule exécution :

| Option | Effet |
|---|---|
| `--network NOM` | Utiliser un autre réseau enregistré |
| `--data-folder DOSSIER` | Utiliser un autre dossier de données |
| `--gbfs-url URL` | Utiliser une autre adresse GBFS |
| `--log-level NIVEAU` | Changer le niveau de journalisation, par exemple `DEBUG` |

### Préparer l’outil

```bash
velo init            # crée la configuration, ou conserve celle qui existe
velo init --force    # rétablit les réglages par défaut et garde les données
velo refresh         # télécharge de nouveau les informations des stations
```

### Consulter le réseau

```bash
velo status
velo station list
velo station search gare
velo station search "^gare.*flandres$"
velo station show 42
```

- `status` affiche les stations en service, hors service, vides et pleines, le nombre de vélos et de places libres et le taux de remplissage. Il signale des informations de stations absentes ou trop anciennes (7 jours par défaut, modifiable avec `--max-age-days`).
- `station search` cherche une partie du nom sans tenir compte des majuscules ni des accents. Il accepte aussi les expressions régulières.
- `station show` attend l’identifiant affiché par `station list` ou `station search`. Le `42` ci-dessus est un exemple.

### Suivre ses favoris

```bash
velo favorites add 42
velo favorites
velo favorites remove 42
```

La liste peut contenir jusqu’à 10 stations.

### Repérer les alertes

```bash
velo alerts
velo alerts --low-bikes 5 --low-docks 3
```

Par défaut, une station est signalée s’il reste 2 vélos ou moins, ou 2 places libres ou moins.

### Tableau de bord

```bash
velo dashboard
velo dashboard --refresh 120
```

Le tableau de bord réunit l’état du réseau, les favoris avec leurs variations depuis le relevé précédent, et les alertes. Il s’actualise toutes les 60 secondes, ce qui est aussi le minimum autorisé. En cas de panne réseau, les dernières données restent affichées. `Ctrl+C` le ferme.

### Interface interactive

```bash
velo tui
velo tui --here
```

L’interface comporte trois onglets : stations, alertes et historique. Elle s’utilise à la souris ou au clavier :

| Touche | Action |
|---|---|
| `/` | Filtrer les stations |
| `Échap` | Effacer le filtre |
| `a` / `d` | Ajouter / retirer un favori |
| `c` | Enregistrer un relevé |
| `r` | Actualiser |
| `q` | Quitter |

Sous Windows, elle s’ouvre dans une nouvelle fenêtre. `--here` la garde dans le terminal courant. Sous Linux et macOS, c’est l’inverse : elle reste dans le terminal, sauf avec `--new-window`.

### Enregistrer des relevés

Un **relevé** est l’état de toutes les stations à un instant donné.

```bash
velo collect --once                        # un seul relevé
velo collect                               # toutes les 2 minutes, jusqu’à Ctrl+C
velo collect --duration 30m                # pendant 30 minutes (unités : s, m, h)
velo collect --until "2026-12-18 18:00"    # jusqu’à cette heure, à Paris
velo collect --interval 60 --duration 2h   # toutes les 60 secondes (le minimum)
```

Un relevé déjà enregistré est ignoré. En cas de panne réseau, la collecte reprend au prochain intervalle. Un bilan s’affiche à l’arrêt.

### Consulter l’historique

Une **période** regroupe des relevés consécutifs sans interruption.

```bash
velo history
velo history --from 2026-11-18 --to 2026-11-19
```

Le numéro de chaque période peut être réutilisé avec `velo query --period`.

### Analyser les relevés

```bash
# Moyennes sur la première période
velo query --metric avg_bikes avg_docks --period 1

# Les 3 stations le plus souvent vides en semaine, entre 7 h et 9 h
velo query --metric empty_rate avg_docks --days weekdays --hours 7-9 --by station --top 3

# Évolution heure par heure sur une journée
velo query --metric avg_bikes --date 2026-11-18 --by hour

# Une station entre deux instants
velo query --metric avg_bikes --station 42 --from "2026-11-18 08:00" --to "2026-11-19 12:00"

# Le même type de résultat sous forme de graphique
velo query --metric avg_bikes empty_rate --by station --top 5 --plot
```

`--metric` est obligatoire et accepte une ou plusieurs métriques :

| Métrique | Signification |
|---|---|
| `avg_bikes` | Nombre moyen de vélos disponibles par station |
| `avg_docks` | Nombre moyen de places libres par station |
| `empty_rate` | Part des observations où la station est vide |
| `full_rate` | Part des observations où la station est pleine |

Les autres options se combinent :

| Option | Effet |
|---|---|
| `--date` | Une journée |
| `--from`, `--to` | Un intervalle, bornes incluses, avec ou sans heure |
| `--period` | Un ou plusieurs numéros de période |
| `--days` | `weekdays`, `weekend` ou des jours, par exemple `lundi mardi` |
| `--hours` | Une plage horaire. `7-9` inclut 7 h et exclut 9 h |
| `--station` | Une seule station |
| `--by` | Regrouper par `station`, `hour`, `weekday` ou `day` |
| `--top` | Garder les N premiers résultats |
| `--plot` | Tracer des barres dans le terminal, à partir de deux groupes |

La commande avertit si la sélection contient des interruptions de collecte. Si aucun relevé ne correspond, elle affiche les périodes disponibles.

### Exporter une carte

```bash
velo map --metric docks --output stations.geojson
velo map --metric empty_rate --output taux-de-vide.geojson
```

Le fichier GeoJSON produit s’ouvre dans un outil de cartographie comme [geojson.io](https://geojson.io). Les couleurs vont du rouge (valeurs basses) au bleu (valeurs hautes), et le gris indique une valeur absente.

`bikes` (par défaut) et `docks` utilisent les données en direct. Les quatre métriques de `query` utilisent l’historique. Un fichier existant n’est jamais remplacé.

### Utiliser plusieurs réseaux

```bash
velo network list
velo network add campus "URL_GBFS_DU_RESEAU"
velo status --network campus
velo network default campus
velo network default vlille
velo network remove campus
```

Remplacez `URL_GBFS_DU_RESEAU` par l’adresse du fichier `gbfs.json` d’un réseau en GBFS 2.x. Chaque réseau a ses propres stations, favoris et relevés. Le réseau par défaut ne peut pas être retiré : il faut d’abord en choisir un autre. Le retrait conserve les fichiers locaux.

## Configuration

`velo init` affiche l’emplacement de `config.yaml`. Par défaut :

| Système | Configuration | Données |
|---|---|---|
| Windows | `%APPDATA%\velo\config.yaml` | `%LOCALAPPDATA%\velo` |
| Linux | `~/.config/velo/config.yaml` | `~/.local/share/velo` |
| macOS | `~/Library/Application Support/velo/config.yaml` | `~/Library/Application Support/velo` |

Le fichier se modifie avec un éditeur de texte :

| Réglage | Valeur par défaut | Rôle |
|---|---|---|
| `network.name` | `V’Lille` | Nom affiché |
| `network.gbfs_url` | `https://media.ilevia.fr/opendata/gbfs.json` | Adresse du réseau |
| `data.folder` | Voir ci-dessus | Dossier de données |
| `refresh.max_age_days` | `7` | Âge maximal des informations de stations, en jours |
| `collect.interval_seconds` | `120` | Intervalle entre deux relevés (60 minimum) |
| `alerts.low_bikes` | `2` | Seuil d’alerte pour les vélos |
| `alerts.low_docks` | `2` | Seuil d’alerte pour les places libres |
| `dashboard.refresh_seconds` | `60` | Actualisation du tableau de bord et de l’interface (60 minimum) |
| `logging.level` | `INFO` | Niveau de journalisation |

Une option passée à la commande est prioritaire sur `config.yaml`, qui est lui-même prioritaire sur les valeurs par défaut. Après un `velo network add`, `default` ou `remove`, les sections `networks` et `default_network` remplacent `network`.

## Données enregistrées

```text
velo/
├── velo.log                     journal
└── vlille/                      un dossier par réseau
    ├── system_information.json
    ├── station_information.json
    ├── vehicle_types.json
    ├── favorites.json
    └── history/
        └── 2026-11-18.csv       un fichier par jour
```

Les CSV contiennent une ligne par station et par relevé, avec des dates en heure de Paris :

```csv
timestamp,station_id,bikes,docks,is_installed,is_renting,is_returning,last_reported
2026-11-18T08:14:00+01:00,42,3,17,true,true,true,2026-11-18T08:13:41+01:00
```

## Choix de conception

### État des stations

Une station est **hors service** si elle n’est pas installée, ou si elle refuse la location ou le retour. Seules les stations en service sont ensuite classées **vides** (aucun vélo), **pleines** (aucune place libre) ou **disponibles**. Une station fermée peut afficher zéro vélo : la compter comme vide fausserait les alertes et les statistiques. Les mêmes règles servent au temps réel et à l’historique.

### Recherche de stations

La recherche est partielle et ignore les majuscules et les accents, pour retrouver une station sans connaître son nom exact : `republique` trouve « République ». Les expressions régulières permettent une recherche plus précise avec la même commande.

### Détection des périodes

Deux relevés appartiennent à la même période si leur écart ne dépasse pas 10 minutes, même de part et d’autre de minuit. Avec un relevé toutes les 2 minutes, ce seuil tolère jusqu’à quatre relevés manqués : une courte panne ne coupe pas la période, mais un vrai arrêt de la collecte reste visible. En contrepartie, un intervalle de collecte supérieur à 10 minutes crée une période par relevé.

### Classement des résultats

Avec `--by station` ou `--top`, les résultats sont triés par valeurs décroissantes, dans l’ordre des métriques demandées. La deuxième métrique départage donc les égalités de la première. Les autres regroupements suivent l’ordre chronologique.

### Gestion des erreurs

Une erreur affiche un message clair et renvoie un code de sortie non nul. Un avertissement laisse la commande se terminer. Les avertissements et les erreurs réseau sont aussi écrits dans `velo.log`.

## Développement et tests

Depuis le dossier du projet :

```bash
uv run pytest
uv run ruff check
```

Les tests simulent les appels au réseau et fonctionnent donc sans connexion une fois les dépendances installées. GitHub Actions les lance sous Linux à chaque pull request, avec une installation complète de la commande `velo`.

| Fichier dans `src/velo/` | Rôle |
|---|---|
| `cli.py` | Commandes et options |
| `config.py`, `initialize.py`, `networks.py` | Configuration, initialisation et réseaux |
| `gbfs.py`, `station_status.py` | Téléchargement et validation des données GBFS |
| `realtime.py`, `favorites_store.py` | Alertes, tableau de bord et favoris |
| `collect.py`, `history.py`, `query.py` | Collecte, historique et analyse |
| `display.py`, `visualizations.py`, `tui.py` | Tableaux, graphiques, carte et interface interactive |
| `journal.py` | Journalisation |

Les règles de contribution sont dans [CONTRIBUTING.md](CONTRIBUTING.md).
