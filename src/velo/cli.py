"""Point d’entrée de la commande velo."""

import argparse
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from velo.collect import save_snapshot
from velo.config import Config, ConfigError, config_path, load_config
from velo.gbfs import GBFSError, fetch_station_status, refresh_metadata
from velo.initialize import initialize


def _init(args: argparse.Namespace) -> int:
    path = config_path()
    try:
        config, written = initialize(
            path, force=args.force, data_folder=args.data_folder, gbfs_url=args.gbfs_url
        )
    except ConfigError as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 1
    except (OSError, RuntimeError) as error:
        print(f"Erreur lors de la préparation des fichiers : {error}", file=sys.stderr)
        return 1
    message = "Configuration écrite" if written else "Configuration conservée"
    print(f"{message} : {path}")
    print(f"Dossier de données prêt : {config.data_folder}")
    try:
        _, station_count = refresh_metadata(config.gbfs_url, config.network_folder)
    except (GBFSError, OSError) as error:
        print(f"Avertissement : {error} Relancez velo refresh.", file=sys.stderr)
    else:
        print(f"Connexion à {config.network_name} : OK ({station_count} stations)")
    return 0


def _network_config(args: argparse.Namespace) -> Config:
    return load_config(config_path()).with_overrides(
        data_folder=args.data_folder, gbfs_url=args.gbfs_url
    )


def _refresh(args: argparse.Namespace) -> int:
    config = _network_config(args)
    updated_at, station_count = refresh_metadata(config.gbfs_url, config.network_folder)
    print(
        f"{config.network_name} : {station_count} stations mises à jour le {updated_at:%d/%m/%Y à %H:%M}."
    )
    return 0


def _collect(args: argparse.Namespace) -> int:
    config = _network_config(args)
    start = datetime.now().astimezone()
    feed = fetch_station_status(config.gbfs_url)
    path, saved = save_snapshot(config.network_folder / "history", feed)
    end = datetime.now().astimezone()
    if saved:
        print(f"Relevé de {len(feed.stations)} stations enregistré dans {path}.")
    else:
        print(f"Relevé déjà enregistré dans {path}.")
    print(
        f"Bilan : {int(saved)} relevé enregistré. Début {start:%H:%M:%S}, fin {end:%H:%M:%S}."
    )
    return 0


def _add_network_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-folder",
        type=Path,
        metavar="DOSSIER",
        help="Utiliser ce dossier de données pour cette exécution.",
    )
    parser.add_argument(
        "--gbfs-url",
        metavar="URL",
        help="Utiliser cette URL de découverte GBFS pour cette exécution.",
    )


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
    init_parser.set_defaults(handler=_init)

    refresh_help = "Mettre à jour les métadonnées du réseau."
    refresh_parser = subparsers.add_parser(
        "refresh", help=refresh_help, description=refresh_help
    )
    refresh_parser.set_defaults(handler=_refresh)

    collect_help = "Enregistrer un relevé du réseau."
    collect_parser = subparsers.add_parser(
        "collect", help=collect_help, description=collect_help
    )
    collect_parser.add_argument(
        "--once", action="store_true", required=True, help="Effectuer un seul relevé."
    )
    collect_parser.set_defaults(handler=_collect)

    for command_parser in (init_parser, refresh_parser, collect_parser):
        _add_network_options(command_parser)

    commands = {
        "status": "Résumer l’état actuel du réseau.",
        "station": "Consulter, rechercher ou lister les stations.",
        "favorites": "Consulter et gérer les stations favorites.",
        "alerts": "Lister les alertes du réseau.",
        "dashboard": "Afficher le tableau de bord en temps réel.",
        "history": "Afficher les périodes de collecte.",
        "query": "Analyser les relevés enregistrés.",
    }
    for name, description in commands.items():
        subparsers.add_parser(name, help=description, description=description)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if hasattr(args, "handler"):
        try:
            return args.handler(args)
        except (GBFSError, ConfigError, OSError, RuntimeError) as error:
            print(f"Erreur : {error}", file=sys.stderr)
            return 1

    parser.exit(1, f"velo {args.command} : commande en cours de développement.\n")
