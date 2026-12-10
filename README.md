# ProjetVeloISEN3

Vélo est un outil en ligne de commande Python pour consulter l’état du réseau V’Lille à partir de ses flux GBFS, suivre ses stations favorites et constituer un historique des disponibilités. Un **relevé** correspond à l’état de toutes les stations à un instant donné. Une **période** regroupe des relevés consécutifs sans interruption.

Ce plan répartit le socle obligatoire entre les trois membres de l’équipe.

Les tableaux du terminal utilisent Rich : les listes de stations, favoris, alertes,
périodes et résultats d’analyse sont présentés en colonnes, avec un affichage adapté
à la largeur du terminal. Les messages d’erreur et confirmations restent lisibles
dans les scripts et les journaux.

## Initialisation et premiers relevés

Depuis le dépôt, lancer `uv run velo init`. La commande affiche l’emplacement de
`config.yaml`, prépare le dossier d’historique et télécharge les métadonnées de
V’Lille. Si le téléchargement échoue, les fichiers locaux restent disponibles et
la commande affiche un avertissement. Vous pouvez modifier le YAML à la main,
puis relancer la commande pour valider vos réglages.

- `uv run velo init --force` rétablit les réglages par défaut et conserve les fichiers de données.
- `uv run velo refresh` télécharge de nouveau les trois fichiers JSON et affiche le nombre de stations et la date de mise à jour.
- `uv run velo collect --once` enregistre l’état courant dans le CSV du jour. Le nom du fichier et `timestamp` suivent le `last_updated` du flux en heure de Paris. Un relevé déjà enregistré est ignoré et un `last_reported` absent reste vide.
- `uv run velo collect` relève le réseau immédiatement, puis à l’intervalle défini dans `collect.interval_seconds`, jusqu’à Ctrl+C. `--interval 60` remplace cet intervalle pour une exécution. Le minimum est de 60 secondes.
- `uv run velo collect --duration 30m` arrête la collecte après 30 minutes. Les unités possibles sont `s`, `m` et `h`. `uv run velo collect --until "2026-12-01 18:00"` l’arrête à l’heure indiquée à Paris. Une requête en cours peut finir avant l’affichage du bilan. En cas de panne réseau, le mode périodique reprend au prochain intervalle.
- Si aucun relevé valide n’a été reçu avant l’arrêt programmé, `collect` renvoie le code de sortie `1`. Un relevé valide déjà enregistré compte comme une collecte réussie sans ajouter de ligne au CSV.
- Les trois commandes acceptent `--data-folder DOSSIER`, `--gbfs-url URL` et `--log-level NIVEAU` pour une seule exécution. Le journal `velo.log` est écrit dans le dossier de données utilisé. Les erreurs et avertissements restent visibles au terminal. Dans le YAML, un chemin relatif dans `data.folder` part du dossier de `config.yaml`.

## Commandes temps réel disponibles

- `uv run velo status` télécharge le flux `station_status` et affiche son horodatage en heure de Paris, les états des stations, les totaux de vélos et de places libres ainsi que le taux de remplissage. La commande avertit si les métadonnées locales sont absentes ou plus anciennes que `refresh.max_age_days`. L’option `--max-age-days JOURS` remplace ce réglage pour une exécution.
- `uv run velo station list` télécharge `station_information` et affiche les identifiants et noms des stations, triés par nom.
- `uv run velo station search TEXTE` recherche dans les noms des stations. La recherche est partielle, insensible à la casse et aux accents, et accepte les expressions régulières Python. Exemples : `uv run velo station search gare` ou `uv run velo station search "^gare.*flandres$"`. Une expression régulière invalide renvoie une erreur.
- `uv run velo station show ID` affiche le nom, les disponibilités et l’état d’une station. Trouvez son identifiant avec `station list` ou `station search`.
- `uv run velo favorites` affiche les favoris avec leur état courant. `uv run velo favorites add ID` ajoute un favori et `uv run velo favorites remove ID` le retire. Les favoris sont enregistrés dans `favorites.json` dans le dossier du réseau, avec une limite de 10 stations.
- `uv run velo alerts` affiche les stations hors service, vides ou presque vides et pleines ou presque pleines. Les seuils inclusifs viennent de `config.yaml` (`alerts.low_bikes` et `alerts.low_docks`) et peuvent être remplacés, par exemple avec `uv run velo alerts --low-bikes 5 --low-docks 3`. Une station hors service n’est pas comptée comme vide ou pleine.
- `uv run velo dashboard` affiche les statistiques du réseau, les favoris avec leurs variations depuis le relevé précédent, et les alertes. Le tableau indique l’heure des données et le temps avant le prochain rafraîchissement. `--refresh 120` remplace `dashboard.refresh_seconds` pour une exécution (60 secondes minimum). Les seuils `--low-bikes` et `--low-docks` sont aussi disponibles. En cas de panne, le dernier relevé reste affiché. Quittez avec Ctrl+C.

Une station est considérée **hors service** si elle n’est pas installée, ne permet pas la location ou ne permet pas le retour. Seules les stations en service sont ensuite classées comme **vides** (aucun vélo), **pleines** (aucune place libre) ou **disponibles**. Ainsi, une station hors service n’est pas comptée comme vide ou pleine.

## Historique et analyse

```powershell
uv run velo history --from 2026-11-18 --to 2026-11-19
uv run velo query --period 1 --metric avg_bikes avg_docks
uv run velo query --days weekdays --hours 7-9 --metric empty_rate avg_docks --by station --top 3
```

- Deux relevés appartiennent à la même période si leur écart ne dépasse pas 10 minutes, même à minuit. Avec l’intervalle par défaut de 2 minutes, ce seuil tolère jusqu’à quatre créneaux manqués. `history` affiche les périodes qui recoupent les dates demandées, bornes incluses, et conserve leur numérotation pour `query --period`.
- `query --date` sélectionne une journée en heure de Paris. Les bornes `--from` et `--to` sont inclusives. Une date seule commence à minuit pour `--from` et finit à la fin de la journée pour `--to`. La plage `--hours 7-9` inclut 7 h et exclut 9 h. Un écart hors des jours et heures demandés ne déclenche pas d’avertissement. Les calculs utilisent les relevés disponibles.
- Avec `--by station` ou `--top`, les résultats sont classés par valeurs décroissantes dans l’ordre des métriques données à `--metric`. Dans le dernier exemple, `avg_docks` départage les stations à taux de vide égal. Si toutes les métriques sont égales, la clé du groupe (par exemple l’identifiant de station) départage les résultats dans l’ordre croissant.

## Répartition du travail

### Personne 1 · Installation, configuration, GBFS et collecte

- [ ] Préparer le paquet Python avec uv dans `src/velo/`, déclarer `velo` dans `[project.scripts]` et mettre en place le point d’entrée `argparse` auquel les autres commandes se raccordent.
- [ ] Créer et valider `config.yaml` au démarrage des commandes. Couvrir le réseau et l’URL de découverte, le dossier de données et les réglages illustrés dans le sujet (cache de 7 jours, collecte toutes les 120 s, tableau de bord toutes les 60 s, seuils d’alerte de 2 vélos et 2 places, niveau `INFO`). Configurer `logging` vers la console et un fichier.
- [ ] Isoler la découverte, le téléchargement et la validation GBFS dans un module. Exposer aux autres commandes des objets Python pour les stations, leur état et le relevé horodaté. Charger l’URL du flux de découverte depuis la configuration et en déduire celles des autres flux.
- [ ] Implémenter `velo init [--force]`. Créer la configuration et le dossier de données, conserver une configuration existante sauf avec `--force`, puis télécharger `system_information`, `station_information` et `vehicle_types`. Si le réseau est indisponible, conserver l’initialisation locale et afficher un avertissement.
- [ ] Implémenter `velo refresh`. Enregistrer les trois fichiers JSON dans le dossier du réseau et afficher la date de mise à jour et le nombre de stations. Fournir un contrôle de leur ancienneté pour `status`.
- [ ] Implémenter `velo collect [--interval SECONDES] [--duration DURÉE | --until "AAAA-MM-JJ HH:MM" | --once]`. Respecter un intervalle minimal de 60 s. Sans mode d’arrêt, collecter jusqu’à Ctrl+C. Journaliser les erreurs réseau et réessayer. Afficher le nombre de relevés enregistrés, le début et la fin à l’arrêt, y compris après Ctrl+C.
- [ ] Écrire les relevés dans les CSV journaliers en accord avec la personne 3. Ajouter les relevés successifs au fichier du jour, changer de fichier à minuit et ignorer un relevé dont le `last_updated` est identique à celui du précédent.
- [ ] Tester les configurations invalides, la découverte GBFS avec des réponses simulées, `init --force`, la reprise après une erreur réseau, le passage de minuit et les doublons de relevés.

### Personne 2 · Commandes temps réel et tableau de bord

- [x] Implémenter `velo status`. Télécharger `station_status` à chaque lancement et afficher le nom du réseau, la date du flux (`last_updated`), le nombre de stations en service, hors service, vides et pleines, les totaux de vélos et places libres et le taux de remplissage. Inviter à lancer `velo refresh` si les fichiers en cache sont trop anciens.
- [x] Implémenter `velo station list`, `velo station search <texte>` et `velo station show <id>`. Afficher les noms et identifiants, documenter la recherche et permettre la consultation par identifiant.
- [x] Implémenter `velo favorites`, `velo favorites add <id>` et `velo favorites remove <id>`. Afficher l’état actuel des favoris et les conserver dans un fichier dédié. Limiter la liste à 10 stations. Gérer l’identifiant inconnu, le doublon, la liste pleine et le retrait d’une station absente. Si la liste est vide, expliquer comment ajouter un favori.
- [x] Implémenter `velo alerts [--low-bikes N] [--low-docks N]`. Grouper les stations hors service, vides ou presque vides, pleines ou presque pleines. Appliquer les seuils inclusifs et exclure les stations hors service des deux autres catégories. Signaler l’absence d’alertes.
- [x] Implémenter `velo dashboard [--refresh SECONDES]` avec un minimum de 60 s. Afficher le réseau, l’horodatage des données, le compte à rebours, les statistiques globales, les variations de vélos et de places libres des favoris et les alertes. Réutiliser les fonctions de `status`, `favorites` et `alerts`. En cas d’erreur réseau, signaler le problème en conservant le dernier affichage. Fermer avec Ctrl+C.
- [x] Définir les états de station à partir de `is_installed`, `is_renting`, `is_returning` et des compteurs. Appliquer les mêmes règles aux relevés historiques et tester les cas limites des seuils, la recherche, les favoris et le tableau de bord.

### Personne 3 · Historique et analyse

- [x] Lire les CSV journaliers du réseau et reconstituer les relevés. Signaler et journaliser les lignes invalides. Définir avec la personne 1 un petit jeu de CSV commun pour les tests.
- [x] Implémenter `velo history [--from AAAA-MM-JJ] [--to AAAA-MM-JJ]`. Reconstituer les périodes selon l’écart entre relevés, y compris à travers minuit et lorsqu’un fichier contient plusieurs périodes. Les numéroter de la plus ancienne à la plus récente et afficher le début, la fin, la durée et le nombre de relevés. Inviter à lancer `velo collect` si l’historique est vide.
- [x] Implémenter `velo query --metric MÉTRIQUE [MÉTRIQUE ...]` avec les filtres `--date`, `--from` / `--to` (dates et heures), `--period N [N ...]` (numéros de `history`), `--days` (`weekdays`, `weekend` ou une liste de jours), `--hours` (par exemple `7-9`) et `--station <id>`. En l’absence de sélection par date ou période, interroger tout l’historique en appliquant les autres filtres demandés.
- [x] Calculer `avg_bikes` et `avg_docks` (moyennes des vélos disponibles et des places libres), `empty_rate` et `full_rate` (proportions des relevés où la station est vide ou pleine). Permettre plusieurs métriques dans une requête, le regroupement avec `--by station|hour|weekday|day` et la limitation du classement avec `--top N`.
- [x] Calculer sur les relevés disponibles et afficher leur nombre. Avertir si la sélection comporte des interruptions. Si elle est vide, afficher les périodes disponibles et renvoyer une erreur.
- [x] Définir et justifier le seuil de séparation des périodes. Documenter le traitement des bornes de dates et d’heures et l’ordre du classement avec plusieurs métriques. Tester les filtres, les regroupements, les métriques, les interruptions et les périodes qui traversent minuit.

## Format des données et règles communes

- Utiliser V’Lille par défaut. Stocker les trois fichiers JSON de métadonnées dans le dossier `vlille/` et les relevés dans `vlille/history/AAAA-MM-JJ.csv`, sous le dossier de données configuré.
- Écrire une ligne par station et par relevé. Utiliser des dates ISO 8601 en heure locale avec décalage horaire et des booléens `true` ou `false`. Respecter strictement l’ordre des colonnes pour pouvoir relire les fichiers des autres groupes.

  ```csv
  timestamp,station_id,bikes,docks,is_installed,is_renting,is_returning,last_reported
  2026-11-18T08:14:00+01:00,42,3,17,true,true,true,2026-11-18T08:13:41+01:00
  ```

- Prévoir une option de commande pour chaque réglage utilisé. Prendre en priorité la valeur passée en option, puis celle de `config.yaml`, puis la valeur par défaut définie dans le code.
- Traiter les erreurs avec un message clair et un code de sortie non nul, sans trace d’exception. Un avertissement permet à la commande de poursuivre. Utiliser `logging` pour les messages de suivi et nommer le réglage concerné en cas de configuration invalide.
- Assurer la compatibilité Windows et Linux avec `pathlib`, `encoding="utf-8"` et `newline=""` pour les CSV. Séparer les calculs de l’affichage, typer le code et écrire les docstrings. Écrire les tests avec `pytest` sur de petits jeux de données et simuler les appels à l’API.

## Intégration et livrables

1. **Avant de coder.** Se mettre d’accord sur les objets station, état et relevé, leurs horodatages et les fonctions que les commandes partageront. Valider avec les personnes 1 et 3 le lien entre `last_updated`, le `timestamp` CSV et le découpage par jour. Partager des exemples GBFS et CSV minimaux pour que chacun puisse avancer en parallèle.
2. **Dès que la collecte fonctionne.** Lancer des collectes sur plusieurs créneaux. Tester `history` et `query` sur des données réelles et sur des données de test couvrant les interruptions et minuit. Vérifier que la définition des états est cohérente entre les commandes temps réel et les métriques.
3. **Avant le rendu.** Vérifier sur Windows et Linux l’installation avec `uv tool install`, le premier lancement avec `velo init`, puis toutes les commandes, dont le tableau de bord. Faire passer `uv run pytest` et `uv run ruff check`.
4. **Dépôt GitHub.** Fournir le code, les tests, `pyproject.toml`, `uv.lock` et le README. Laisser `.venv` et les collectes volumineuses hors du dépôt. Compléter le README avec l’installation de uv jusqu’au premier lancement, des exemples pour chaque commande et la justification des choix de classification, de recherche et de détection des périodes. Envoyer le lien du dépôt à l’enseignant et lui donner accès s’il est privé.
5. **Vidéo de 8 à 10 minutes.** La personne 1 présente l’installation depuis le dépôt et la collecte. La personne 2 montre les commandes sur les données en direct, dont le tableau de bord. La personne 3 démontre l’historique et une requête sur des relevés préparés. Présenter aussi les éventuels bonus réalisés.

## Fonctionnalités avancées proposées

L’énoncé accorde un bonus lorsque le socle obligatoire est complet et que les extensions réalisées sont testées et documentées. Trois extensions sont disponibles, puis le tableau liste les autres propositions.

### Plusieurs réseaux GBFS

```powershell
uv run velo network list
uv run velo network add campus "URL_GBFS_DU_RESEAU"
uv run velo network default campus
uv run velo status --network vlille
uv run velo refresh --network vlille campus
uv run velo network default vlille
uv run velo network remove campus
```

Remplacez `URL_GBFS_DU_RESEAU` par l’adresse du flux de découverte GBFS 2.x. L’ajout télécharge les métadonnées du réseau. Chaque réseau a son propre dossier pour le cache, les favoris et les relevés. V’Lille conserve son dossier `vlille`. Les horaires des commandes restent exprimés en heure de Paris.

L’option `--network NOM` remplace le réseau par défaut pour une commande. Sans cette option, `velo refresh` actualise tous les réseaux configurés. Si une URL temporaire est fournie avec `--gbfs-url`, `refresh` vise un seul réseau. Pour retirer le réseau par défaut, choisissez d’abord un autre réseau. Le retrait conserve les fichiers locaux. Un identifiant dont le dossier contient des relevés ou des favoris reste réservé pour protéger ces données.

### Graphiques et carte

```powershell
uv run velo query --metric avg_bikes empty_rate --by station --top 5 --plot
uv run velo map --network vlille --metric docks --output stations.geojson
uv run velo map --network vlille --metric empty_rate --output taux-de-vide.geojson
```

- `query --plot` trace des barres dans le terminal, avec une échelle par métrique. Si la requête renvoie moins de deux groupes, elle affiche un avertissement et conserve ses résultats sous forme de texte.
- `velo map` produit du GeoJSON. `bikes` et `docks` utilisent les disponibilités en direct. `avg_bikes`, `avg_docks`, `empty_rate` et `full_rate` utilisent l’historique et les coordonnées du cache du réseau. La propriété `marker-color` représente la valeur, du rouge pour les valeurs basses au bleu pour les plus hautes. Le gris indique une valeur absente. Sans `--output`, le GeoJSON est envoyé à la sortie standard.

### Extensions restantes

| Fonctionnalité | Difficulté | Comportement attendu |
|---|---|---|
| Station la plus proche | Intermédiaire | Géocoder une adresse avec une API et indiquer les stations les plus proches. |
| Requêtes multi-réseaux | Avancé | Appliquer une même requête à plusieurs réseaux et comparer les résultats. |
| Tableau de bord multi-réseaux | Avancé | Afficher plusieurs réseaux en parallèle. |
| Tableau de bord interactif | Avancé | Chercher et sélectionner une station dans le tableau de bord, puis ouvrir sa fiche. |
| Base de données | Avancé | Stocker les relevés et exécuter les requêtes dans une base SQL, par exemple SQLite. |
| Plusieurs versions de GBFS | Avancé | Prendre en charge des réseaux qui publient aussi leurs flux en GBFS 1.x ou 3.0. |
| Service web | Avancé | Rendre les requêtes accessibles par une API web, par exemple avec FastAPI. |
| Interface graphique | Avancé | Proposer une interface graphique pour utiliser l’outil. |

## Convention des messages de commit

Les messages de commit doivent suivre le format suivant :

```text
<type>(<portée>): <description en français>
```

- `feat` : ajouter une fonctionnalité
- `fix` : corriger un problème
- `docs` : modifier la documentation
- `chore` : effectuer une maintenance technique
- `refactor` : restructurer du code sans changer son comportement
- `test` : ajouter ou modifier des tests
- `build` : modifier le système de build ou les dépendances
- `ci` : modifier l’intégration continue

La description commence par un verbe à l’infinitif, reste concise et ne dépasse pas idéalement 72 caractères.
La portée est facultative. Exemples :

```text
feat(velo): ajouter la réservation d’un vélo
docs: documenter les conventions de commit
chore(uv): configurer le projet avec UV
```

## Contributions assistées par IA

Les outils d’IA ne doivent jamais s’ajouter comme co-auteurs dans les messages de commit.
Les commits doivent refléter uniquement l’identité de la personne qui les réalise.

## Contribution au projet

Les collaborateurs comme les outils d’IA doivent proposer leurs changements par pull request.
Ne poussez jamais directement sur `main` ni sur une autre branche partagée : créez une branche dédiée,
poussez cette branche, puis ouvrez une pull request vers `main`.
Attendez la revue et la validation de la pull request avant l’intégration des changements.
