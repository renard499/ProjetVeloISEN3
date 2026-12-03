"""Point d’entrée de la commande velo."""

import argparse
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from time import time

from velo.config import ConfigError, config_path, load_config
from velo.gbfs import GbfsError, fetch_station_information, fetch_station_status
from velo.initialize import initialize
from velo.station_status import StationStatusError, parse_station_status, summarize


def _init(args: argparse.Namespace) -> int:
    path = config_path()
    try:
        folder, written = initialize(
            path, force=args.force, data_folder=args.data_folder
        )
    except ConfigError as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1
    except (OSError, RuntimeError) as error:
        print(f"Erreur lors de la préparation des fichiers : {error}", file=sys.stderr)
        return 1
    message = "Configuration écrite" if written else "Configuration conservée"
    print(f"{message} : {path}")
    print(f"Dossier de données prêt : {folder}")
    return 0


def _status() -> int:
    """Télécharger puis afficher le résumé du réseau."""
    try:
        config = load_config(config_path())
        payload = fetch_station_status(config.gbfs_url)
        feed = parse_station_status(payload)
        summary = summarize(feed)
        updated_at = datetime.fromtimestamp(feed.last_updated).astimezone()
        metadata_stale = _metadata_are_stale(
            config.data_folder / "vlille", config.max_age_days
        )
    except (
        ConfigError,
        GbfsError,
        StationStatusError,
        OSError,
        OverflowError,
        ValueError,
    ) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1

    print(f"{config.network_name} - données du {updated_at:%d/%m/%Y à %H:%M}")
    print(
        f"Stations en service {summary.in_service} / {summary.station_count} "
        f"hors service {summary.out_of_service}"
    )
    print(f"vides {summary.empty} pleines {summary.full}")
    print(f"Vélos disponibles {summary.bikes} places libres {summary.docks}")
    print(f"taux de remplissage {summary.fill_rate:.0f} %")
    if metadata_stale:
        print(
            "Avertissement : les métadonnées sont absentes ou trop anciennes. "
            "Lancez velo refresh."
        )
    return 0


def _metadata_are_stale(metadata_folder: Path, max_age_days: int) -> bool:
    """Vérifier la présence et l'ancienneté des métadonnées statiques."""
    filenames = (
        "system_information.json",
        "station_information.json",
        "vehicle_types.json",
    )
    cutoff = time() - max_age_days * 24 * 60 * 60
    for filename in filenames:
        path = metadata_folder / filename
        try:
            if path.stat().st_mtime < cutoff:
                return True
        except FileNotFoundError:
            return True
    return False


def _station_list() -> int:
    """Télécharger et afficher les identifiants et noms des stations."""
    try:
        config = load_config(config_path())
        stations = fetch_station_information(config.gbfs_url)
    except (ConfigError, GbfsError, OSError) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1

    print("ID Station")
    for station in sorted(stations, key=lambda item: (item.name.casefold(), item.station_id)):
        print(f"{station.station_id} {station.name}")
    if not stations:
        print("Aucune station trouvée.")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Lire les arguments et lancer la commande demandée."""
    parser = argparse.ArgumentParser(
        prog="velo",
        description="Consulter le réseau V’Lille et analyser ses relevés.",
    )
    subparsers = parser.add_subparsers(dest="command", title="commandes")
    init_help = "Initialiser la configuration et le dossier de données."
    init_parser = subparsers.add_parser("init", help=init_help, description=init_help)
    init_parser.add_argument(
        "--force", action="store_true", help="Rétablir la configuration par défaut."
    )
    init_parser.add_argument(
        "--data-folder",
        type=Path,
        metavar="DOSSIER",
        help="Utiliser ce dossier de données pour cette exécution.",
    )
    commands = {
        "refresh": "Mettre à jour les métadonnées du réseau.",
        "favorites": "Consulter et gérer les stations favorites.",
        "alerts": "Lister les alertes du réseau.",
        "dashboard": "Afficher le tableau de bord en temps réel.",
        "collect": "Enregistrer des relevés du réseau.",
        "history": "Afficher les périodes de collecte.",
        "query": "Analyser les relevés enregistrés.",
    }
    for name, description in commands.items():
        subparsers.add_parser(name, help=description, description=description)

    status_help = "Résumer l’état actuel du réseau."
    subparsers.add_parser("status", help=status_help, description=status_help)
    station_help = "Consulter, rechercher ou lister les stations."
    station_parser = subparsers.add_parser(
        "station", help=station_help, description=station_help
    )
    station_subparsers = station_parser.add_subparsers(
        dest="station_command", title="commandes station"
    )
    station_list_help = "Lister les identifiants et noms des stations."
    station_subparsers.add_parser(
        "list", help=station_list_help, description=station_list_help
    )

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "init":
        return _init(args)
    if args.command == "status":
        return _status()
    if args.command == "station" and args.station_command == "list":
        return _station_list()
    if args.command == "station":
        station_parser.print_help()
        return 0

    parser.exit(1, f"velo {args.command} : commande en cours de développement.\n")
