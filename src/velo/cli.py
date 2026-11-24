"""Point d’entrée de la commande velo."""

import argparse
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Lire les arguments et lancer la commande demandée."""
    parser = argparse.ArgumentParser(
        prog="velo",
        description="Consulter le réseau V’Lille et analyser ses relevés.",
    )
    subparsers = parser.add_subparsers(dest="command", title="commandes")
    commands = {
        "init": "Initialiser la configuration et le dossier de données.",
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

    parser.exit(1, f"velo {args.command} : commande en cours de développement.\n")
