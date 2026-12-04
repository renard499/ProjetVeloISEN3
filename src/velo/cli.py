"""Point d’entrée de la commande velo."""

import argparse
import logging
import re
import sys
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from velo.collect import PARIS, run_collection
from velo.config import LOG_LEVELS, Config, ConfigError, config_path, load_config
from velo.favorites_store import (
    FavoritesError,
    add_favorite,
    load_favorites,
    remove_favorite,
)
from velo.gbfs import (
    GBFSError,
    fetch_station_information,
    fetch_station_status,
    load_stations,
    metadata_stale,
    refresh_metadata,
)
from velo.history import (
    Period,
    detect_interruptions,
    detect_periods,
    get_history_folder,
    read_history,
)
from velo.initialize import initialize
from velo.journal import command_log
from velo.query import (
    GROUP_BY_CHOICES,
    METRICS,
    QueryFilters,
    filter_releves,
    format_metric_value,
    parse_days,
    parse_hours,
    parse_time_bound,
    resolve_time_bounds,
    run_query,
)
from velo.station_status import StationStatusFeed, summarize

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


def _status(args: argparse.Namespace) -> int:
    config = _network_config(args)
    max_age_days = (
        config.max_age_days if args.max_age_days is None else args.max_age_days
    )
    if max_age_days < 0:
        raise ConfigError("--max-age-days doit être supérieur ou égal à 0.")

    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            feed = fetch_station_status(config.gbfs_url)
            updated_at = datetime.fromtimestamp(feed.last_updated, tz=PARIS)
            stale = metadata_stale(config.network_folder, max_age_days)
        except (ValueError, OSError, OverflowError) as error:
            logger.error("Erreur : %s", error)
            return 1
        if stale:
            logger.warning(
                "Avertissement : les métadonnées sont absentes ou trop anciennes. "
                "Lancez velo refresh."
            )

    summary = summarize(feed)
    print(f"{config.network_name} - données du {updated_at:%d/%m/%Y à %H:%M}")
    print(
        f"Stations en service {summary.in_service} / {summary.station_count} "
        f"hors service {summary.out_of_service}"
    )
    print(f"vides {summary.empty} pleines {summary.full}")
    print(f"Vélos disponibles {summary.bikes} places libres {summary.docks}")
    print(f"Taux de remplissage {summary.fill_rate:.0f} %")
    return 0


def _station_list(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            stations = fetch_station_information(config.gbfs_url)
        except GBFSError as error:
            logger.error("Erreur : %s", error)
            return 1

    print("ID Station")
    for station in sorted(
        stations, key=lambda item: (item.name.casefold(), item.station_id)
    ):
        print(f"{station.station_id} {station.name}")
    if not stations:
        print("Aucune station trouvée.")
    return 0


def _normalize_station_search(value: str) -> str:
    """Normaliser la casse et les accents pour chercher dans les noms."""
    decomposed = unicodedata.normalize("NFD", value.casefold())
    return "".join(
        character
        for character in decomposed
        if unicodedata.category(character) != "Mn"
    )


def _station_search(args: argparse.Namespace) -> int:
    """Chercher les stations dont le nom correspond à une expression régulière."""
    pattern = _normalize_station_search(args.text)
    try:
        expression = re.compile(pattern)
    except re.error as error:
        raise ConfigError(f"Expression régulière invalide : {error}") from error

    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            stations = fetch_station_information(config.gbfs_url)
        except GBFSError as error:
            logger.error("Erreur : %s", error)
            return 1

    matches = [
        station
        for station in stations
        if expression.search(_normalize_station_search(station.name))
    ]
    print("ID Station")
    for station in sorted(
        matches, key=lambda item: (item.name.casefold(), item.station_id)
    ):
        print(f"{station.station_id} {station.name}")
    if not matches:
        print(f"Aucune station ne correspond à {args.text!r}.")
    return 0


def _station_status_by_id(config: Config) -> tuple[dict[str, str], StationStatusFeed]:
    stations = fetch_station_information(config.gbfs_url)
    feed = fetch_station_status(config.gbfs_url)
    return ({station.station_id: station.name for station in stations}, feed)


def _favorites(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            favorites = load_favorites(config.network_folder)
        except FavoritesError as error:
            logger.error("Erreur : %s", error)
            return 1
        if not favorites:
            print("Aucun favori. Ajoutez une station avec `velo favorites add <id>`.")
            return 0
        try:
            names, feed = _station_status_by_id(config)
        except GBFSError as error:
            logger.error("Erreur : %s", error)
            return 1

    status_by_id = {station.station_id: station for station in feed.stations}
    print("ID Station Vélos Places État")
    for station_id in favorites:
        name = names.get(station_id, station_id)
        status = status_by_id.get(station_id)
        if status is None:
            print(f"{station_id} {name} données indisponibles")
            continue
        if not status.is_in_service:
            state = "Hors service"
        elif status.bikes == 0:
            state = "Vide"
        elif status.docks == 0:
            state = "Pleine"
        else:
            state = "En service"
        print(f"{station_id} {name} {status.bikes} {status.docks} {state}")
    return 0


def _favorite_add(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            stations = fetch_station_information(config.gbfs_url)
            if args.station_id not in {station.station_id for station in stations}:
                raise FavoritesError(f"La station {args.station_id} n'existe pas.")
            add_favorite(config.network_folder, args.station_id)
        except (FavoritesError, GBFSError, OSError) as error:
            logger.error("Erreur : %s", error)
            return 1
    print(f"Station {args.station_id} ajoutée aux favoris.")
    return 0


def _favorite_remove(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            remove_favorite(config.network_folder, args.station_id)
        except (FavoritesError, OSError) as error:
            logger.error("Erreur : %s", error)
            return 1
    print(f"Station {args.station_id} retirée des favoris.")
    return 0


def _alerts(args: argparse.Namespace) -> int:
    config = _network_config(args)
    low_bikes = config.low_bikes if args.low_bikes is None else args.low_bikes
    low_docks = config.low_docks if args.low_docks is None else args.low_docks
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            names, feed = _station_status_by_id(config)
        except GBFSError as error:
            logger.error("Erreur : %s", error)
            return 1

    out_of_service: list[tuple[str, str]] = []
    low_bike_stations: list[tuple[str, str, int]] = []
    low_dock_stations: list[tuple[str, str, int]] = []
    for station in feed.stations:
        station_name = names.get(station.station_id, station.station_id)
        if not station.is_in_service:
            out_of_service.append((station.station_id, station_name))
            continue
        if station.bikes <= low_bikes:
            low_bike_stations.append(
                (station.station_id, station_name, station.bikes)
            )
        if station.docks <= low_docks:
            low_dock_stations.append(
                (station.station_id, station_name, station.docks)
            )

    updated_at = datetime.fromtimestamp(feed.last_updated, tz=PARIS)
    print(f"{config.network_name} - alertes du {updated_at:%d/%m/%Y à %H:%M}")
    _print_alert_group("Hors service", out_of_service)
    _print_alert_group("Vides ou presque", low_bike_stations, "vélos")
    _print_alert_group("Pleines ou presque", low_dock_stations, "places")
    if not (out_of_service or low_bike_stations or low_dock_stations):
        print("Aucune alerte.")
    return 0


def _print_alert_group(
    title: str,
    stations: list[tuple[str, str]] | list[tuple[str, str, int]],
    unit: str | None = None,
) -> None:
    print(f"{title} ({len(stations)})")
    for station in stations:
        if unit is None:
            station_id, name = station
            print(f"  {station_id} {name}")
        else:
            station_id, name, count = station
            print(f"  {station_id} {name} ({count} {unit})")


def _format_duration(delta: timedelta) -> str:
    total_seconds = int(delta.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m"
    return f"{seconds}s"


def _format_period(period: Period) -> str:
    plural = "s" if period.count > 1 else ""
    return (
        f"Période {period.number} : {period.start:%d/%m/%Y %H:%M:%S} -> "
        f"{period.end:%d/%m/%Y %H:%M:%S} | durée : {_format_duration(period.duration)} | "
        f"{period.count} relevé{plural}"
    )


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
        print(_format_period(period))
    return 0


def _station_names(config: Config) -> dict[str, str]:
    try:
        return {s.station_id: s.name for s in load_stations(config.network_folder)}
    except GBFSError:
        return {}


def _query(args: argparse.Namespace) -> int:
    date_from, date_to = resolve_time_bounds(args.date_from, args.date_to)
    days = parse_days(args.days) if args.days is not None else None
    metrics = tuple(dict.fromkeys(args.metrics))
    filters = QueryFilters(
        date=args.date,
        date_from=date_from,
        date_to=date_to,
        periods=tuple(args.periods) if args.periods is not None else None,
        days=days,
        hours=args.hours,
        station=args.station,
    )
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        all_releves = read_history(get_history_folder(config.data_folder))
        if not all_releves:
            print(
                "Erreur : historique vide. Lancez `velo collect` pour enregistrer des relevés.",
                file=sys.stderr,
            )
            return 1
        periods = detect_periods(all_releves)
        selected = filter_releves(all_releves, filters, periods=periods)
        if not selected:
            print(
                "Erreur : aucun relevé ne correspond aux critères demandés.",
                file=sys.stderr,
            )
            print("Périodes disponibles :", file=sys.stderr)
            for period in periods:
                print(f"  {_format_period(period)}", file=sys.stderr)
            return 1

        interruptions = detect_interruptions(selected)
        if interruptions:
            plural_i = "s" if len(interruptions) > 1 else ""
            logger.warning(
                "Avertissement : la sélection comporte %d interruption%s (%d périodes continues).",
                len(interruptions),
                plural_i,
                len(interruptions) + 1,
            )

    rows = run_query(selected, metrics, group_by=args.group_by, top=args.top)
    station_names = (
        _station_names(config)
        if filters.station is not None or args.group_by == "station"
        else {}
    )
    plural = "s" if len(selected) > 1 else ""
    print(f"{len(selected)} relevé{plural} sélectionné{plural}")
    if filters.station is not None:
        name = station_names.get(filters.station)
        station_label = (
            f"{filters.station} ({name})" if name is not None else filters.station
        )
        print(f"Station : {station_label}")
    if args.group_by is None:
        for metric in metrics:
            print(f"{metric} : {format_metric_value(metric, rows[0].metrics[metric])}")
    else:
        for row in rows:
            label = row.label
            if args.group_by == "station":
                name = station_names.get(str(row.key))
                if name is not None:
                    label = f"{row.key} ({name})"
            values = " | ".join(
                f"{metric} : {format_metric_value(metric, row.metrics[metric])}"
                for metric in metrics
            )
            print(f"{label} : {values}")
    return 0


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "date valide attendue au format AAAA-MM-JJ."
        ) from None


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(
            "entier positif supérieur ou égal à 1 attendu."
        )
    return number


def _non_negative_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(
            "entier positif ou nul attendu."
        )
    return number


def _non_empty_text(value: str) -> str:
    clean = value.strip()
    if not clean:
        raise argparse.ArgumentTypeError("valeur non vide attendue.")
    return clean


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

    query_help = "Analyser les relevés enregistrés."
    query_parser = subparsers.add_parser(
        "query", help=query_help, description=query_help
    )
    query_parser.add_argument(
        "--metric",
        dest="metrics",
        required=True,
        nargs="+",
        choices=METRICS,
        metavar="MÉTRIQUE",
        help=f"Métriques à calculer ({', '.join(METRICS)}).",
    )
    query_parser.add_argument(
        "--date",
        type=_iso_date,
        metavar="AAAA-MM-JJ",
        help="Filtrer sur une journée précise.",
    )
    query_parser.add_argument(
        "--from",
        dest="date_from",
        type=parse_time_bound,
        metavar="DATE_HEURE",
        help="Borne de début (AAAA-MM-JJ ou \"AAAA-MM-JJ HH:MM\").",
    )
    query_parser.add_argument(
        "--to",
        dest="date_to",
        type=parse_time_bound,
        metavar="DATE_HEURE",
        help="Borne de fin (AAAA-MM-JJ ou \"AAAA-MM-JJ HH:MM\").",
    )
    query_parser.add_argument(
        "--period",
        dest="periods",
        nargs="+",
        type=_positive_int,
        metavar="N",
        help="Numéro(s) de période issue(s) de velo history.",
    )
    query_parser.add_argument(
        "--days",
        nargs="+",
        metavar="JOURS",
        help="Jours ciblés : weekdays, weekend ou noms de jours.",
    )
    query_parser.add_argument(
        "--hours",
        type=parse_hours,
        metavar="PLAGE",
        help="Plage horaire en heure de Paris (ex. 7-9).",
    )
    query_parser.add_argument(
        "--station",
        type=_non_empty_text,
        metavar="ID",
        help="Limiter l'analyse à une station.",
    )
    query_parser.add_argument(
        "--by",
        dest="group_by",
        choices=GROUP_BY_CHOICES,
        help=f"Regrouper les résultats ({', '.join(GROUP_BY_CHOICES)}).",
    )
    query_parser.add_argument(
        "--top",
        type=_positive_int,
        metavar="N",
        help="Limiter le classement aux N premiers résultats.",
    )
    query_parser.set_defaults(handler=_query)

    status_help = "Résumer l’état actuel du réseau."
    status_parser = subparsers.add_parser(
        "status", help=status_help, description=status_help
    )
    status_parser.add_argument(
        "--max-age-days",
        type=int,
        metavar="JOURS",
        help="Âge maximal des métadonnées du réseau.",
    )
    status_parser.set_defaults(handler=_status)

    station_help = "Consulter, rechercher ou lister les stations."
    station_parser = subparsers.add_parser(
        "station", help=station_help, description=station_help
    )
    station_subparsers = station_parser.add_subparsers(title="commandes station")
    station_list_help = "Lister les identifiants et noms des stations."
    station_list_parser = station_subparsers.add_parser(
        "list", help=station_list_help, description=station_list_help
    )
    station_list_parser.set_defaults(handler=_station_list)
    station_search_help = "Chercher des stations par nom ou expression régulière."
    station_search_parser = station_subparsers.add_parser(
        "search", help=station_search_help, description=station_search_help
    )
    station_search_parser.add_argument(
        "text",
        type=_non_empty_text,
        metavar="TEXTE",
        help="Texte ou expression régulière (recherche partielle insensible à la casse/aux accents).",
    )
    station_search_parser.set_defaults(handler=_station_search)

    favorites_help = "Consulter et gérer les stations favorites."
    favorites_parser = subparsers.add_parser(
        "favorites", help=favorites_help, description=favorites_help
    )
    favorites_parser.set_defaults(handler=_favorites)
    favorites_subparsers = favorites_parser.add_subparsers(
        dest="favorites_command", title="commandes favorites"
    )
    favorites_add_parser = favorites_subparsers.add_parser(
        "add", help="Ajouter une station favorite."
    )
    favorites_add_parser.add_argument("station_id", metavar="ID")
    favorites_add_parser.set_defaults(handler=_favorite_add)
    favorites_remove_parser = favorites_subparsers.add_parser(
        "remove", help="Retirer une station des favoris."
    )
    favorites_remove_parser.add_argument("station_id", metavar="ID")
    favorites_remove_parser.set_defaults(handler=_favorite_remove)

    alerts_help = "Lister les stations qui nécessitent une attention."
    alerts_parser = subparsers.add_parser(
        "alerts", help=alerts_help, description=alerts_help
    )
    alerts_parser.add_argument(
        "--low-bikes",
        type=_non_negative_int,
        metavar="N",
        help="Seuil inclusif de vélos disponibles (défaut : configuration).",
    )
    alerts_parser.add_argument(
        "--low-docks",
        type=_non_negative_int,
        metavar="N",
        help="Seuil inclusif de places libres (défaut : configuration).",
    )
    alerts_parser.set_defaults(handler=_alerts)

    for command_parser in (
        init_parser,
        refresh_parser,
        collect_parser,
        history_parser,
        query_parser,
        status_parser,
        station_list_parser,
        station_search_parser,
        favorites_parser,
        favorites_add_parser,
        favorites_remove_parser,
        alerts_parser,
    ):
        _add_network_options(command_parser)

    commands = {
        "dashboard": "Afficher le tableau de bord en temps réel.",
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
        except (
            FavoritesError,
            GBFSError,
            ConfigError,
            OSError,
            RuntimeError,
        ) as error:
            print(f"Erreur : {error}", file=sys.stderr)
            return 1
    if args.command == "station":
        station_parser.print_help()
        return 0

    parser.exit(1, f"velo {args.command} : commande en cours de développement.\n")
