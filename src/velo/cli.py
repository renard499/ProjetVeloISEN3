"""Point d’entrée de la commande velo."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from velo.config import ConfigError, config_path
from velo.initialize import initialize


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
        "status": "Résumer l’état actuel du réseau.",
        "station": "Consulter, rechercher ou lister les stations.",
        "favorites": "Consulter et gérer les stations favorites.",
        "alerts": "Lister les alertes du réseau.",
        "dashboard": "Afficher le tableau de bord en temps réel.",
        "collect": "Enregistrer des relevés du réseau.",
        "history": "Afficher les périodes de collecte.",
        "query": "Analyser les relevés enregistrés.",
    }
    for name, description in commands.items():
        subparsers.add_parser(name, help=description, description=description)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "init":
        return _init(args)

    parser.exit(1, f"velo {args.command} : commande en cours de développement.\n")
