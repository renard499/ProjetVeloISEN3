"""Point d’entrée de la commande velo."""

import argparse
import logging
import re
import sys
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from velo.collect import PARIS, run_collection
from velo.config import LOG_LEVELS, Config, ConfigError, config_path, load_config
from velo.gbfs import GBFSError, refresh_metadata
from velo.history import detect_periods, get_history_folder, read_history
from velo.initialize import initialize
from velo.journal import command_log

logger = logging.getLogger(__name__)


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
    with command_log(config.data_folder, args.log_level or config.log_level):
        logger.debug("Configuration utilisée : %s", path)
        try:
            _, station_count = refresh_metadata(config.gbfs_url, config.network_folder)
        except (GBFSError, OSError) as error:
            logger.warning("Avertissement : %s Relancez velo refresh.", error)
        else:
            print(f"Connexion à {config.network_name} : OK ({station_count} stations)")
    return 0


def _network_config(args: argparse.Namespace) -> Config:
    return load_config(config_path()).with_overrides(
        data_folder=args.data_folder, gbfs_url=args.gbfs_url
    )


def _refresh(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        logger.debug("Mise à jour de %s.", config.network_name)
        try:
            updated_at, station_count = refresh_metadata(
                config.gbfs_url, config.network_folder
            )
        except (GBFSError, OSError) as error:
            logger.error("Erreur : %s", error)
            return 1
    print(
        f"{config.network_name} : {station_count} stations mises à jour le {updated_at:%d/%m/%Y à %H:%M}."
    )
    return 0


def _collect(args: argparse.Namespace) -> int:
    config = _network_config(args)
    interval = config.interval_seconds if args.interval is None else args.interval
    if interval < 60:
        raise ConfigError("--interval doit être supérieur ou égal à 60 secondes.")
    start = datetime.now(PARIS)
    with command_log(config.data_folder, args.log_level or config.log_level):
        total, result = run_collection(
            config,
            interval=interval,
            duration=args.duration,
            until=args.until,
            once=args.once,
        )
        end = datetime.now(PARIS)
        plural = "s" if total != 1 else ""
        summary = (
            f"Bilan : {total} relevé{plural} enregistré{plural}. "
            f"Début {start:%d/%m/%Y %H:%M:%S}, fin {end:%d/%m/%Y %H:%M:%S}."
        )
        logger.debug("%s", summary)
    print(summary)
    return result


def _format_duration(delta: timedelta) -> str:
    total_seconds = int(delta.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m"
    return f"{seconds}s"


def _history(args: argparse.Namespace) -> int:
    if args.date_from and args.date_to and args.date_from > args.date_to:
        raise ConfigError("--from doit être antérieure ou égale à --to.")
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        releves = read_history(get_history_folder(config.data_folder))
    periods = detect_periods(releves)
    if not periods:
        print("Historique vide. Lancez `velo collect` pour enregistrer des relevés.")
        return 0
    filtered = [
        period
        for period in periods
        if (args.date_from is None or period.end.date() >= args.date_from)
        and (args.date_to is None or period.start.date() <= args.date_to)
    ]
    if not filtered:
        print("Aucune période pour les dates demandées.")
        return 0
    for period in filtered:
        plural = "s" if period.count > 1 else ""
        print(
            f"Période {period.number} : {period.start:%d/%m/%Y %H:%M:%S} -> "
            f"{period.end:%d/%m/%Y %H:%M:%S} | durée : {_format_duration(period.duration)} | "
            f"{period.count} relevé{plural}"
        )
    return 0


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "date valide attendue au format AAAA-MM-JJ."
        ) from None


def _duration(value: str) -> int:
    error = argparse.ArgumentTypeError(
        "durée positive attendue, par exemple 30m ou 2h."
    )
    match = re.fullmatch(r"([0-9]+)([smh])", value)
    if match is None:
        raise error
    try:
        seconds = int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]]
        float(seconds)
    except ValueError, OverflowError:
        raise error from None
    if seconds <= 0:
        raise error
    return seconds


def _until(value: str) -> datetime:
    try:
        local = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=PARIS)
        if datetime.fromtimestamp(local.timestamp(), PARIS) == local:
            return local
    except ValueError, OverflowError, OSError:
        pass
    raise argparse.ArgumentTypeError(
        'date valide attendue en heure de Paris, format "AAAA-MM-JJ HH:MM".'
    )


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
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=LOG_LEVELS,
        help="Utiliser ce niveau de journalisation pour cette exécution.",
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

    collect_help = "Enregistrer les relevés du réseau."
    collect_parser = subparsers.add_parser(
        "collect", help=collect_help, description=collect_help
    )
    collect_parser.add_argument(
        "--interval",
        type=int,
        metavar="SECONDES",
        help="Intervalle entre relevés (60 s minimum).",
    )
    stop_options = collect_parser.add_mutually_exclusive_group()
    stop_options.add_argument(
        "--once", action="store_true", help="Effectuer un seul relevé."
    )
    stop_options.add_argument(
        "--duration",
        type=_duration,
        metavar="DURÉE",
        help="Arrêter après une durée (ex. 30m).",
    )
    stop_options.add_argument(
        "--until",
        type=_until,
        metavar='"AAAA-MM-JJ HH:MM"',
        help="Arrêter à cette heure à Paris.",
    )
    collect_parser.set_defaults(handler=_collect)

    history_help = "Afficher les périodes de collecte."
    history_parser = subparsers.add_parser(
        "history", help=history_help, description=history_help
    )
    history_parser.add_argument(
        "--from",
        dest="date_from",
        type=_iso_date,
        metavar="AAAA-MM-JJ",
        help="Afficher les périodes à partir de cette date.",
    )
    history_parser.add_argument(
        "--to",
        dest="date_to",
        type=_iso_date,
        metavar="AAAA-MM-JJ",
        help="Afficher les périodes jusqu'à cette date.",
    )
    history_parser.set_defaults(handler=_history)

    for command_parser in (
        init_parser,
        refresh_parser,
        collect_parser,
        history_parser,
    ):
        _add_network_options(command_parser)

    commands = {
        "status": "Résumer l’état actuel du réseau.",
        "station": "Consulter, rechercher ou lister les stations.",
        "favorites": "Consulter et gérer les stations favorites.",
        "alerts": "Lister les alertes du réseau.",
        "dashboard": "Afficher le tableau de bord en temps réel.",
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
