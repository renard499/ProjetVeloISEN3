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
from velo.config import (
    LOG_LEVELS,
    Config,
    ConfigError,
    config_path,
    load_config,
    network_id,
)
from velo.display import make_table, print_panel, print_table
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
    detect_periods,
    read_history,
)
from velo.initialize import initialize
from velo.journal import command_log
from velo.networks import change_network, register_network
from velo.query import (
    GROUP_BY_CHOICES,
    METRICS,
    QueryFilters,
    count_query_interruptions,
    filter_releves,
    format_metric_value,
    parse_days,
    parse_hours,
    parse_time_bound,
    resolve_time_bounds,
    run_query,
)
from velo.realtime import (
    NO_FAVORITES,
    alert_rows,
    favorite_rows,
    fetch_named_status,
    run_dashboard,
    state_label,
    summary_rows,
)
from velo.visualizations import MAP_METRICS, query_plot, station_geojson

logger = logging.getLogger(__name__)


def _init(args: argparse.Namespace) -> int:
    path = config_path()
    try:
        config, written = initialize(
            path,
            force=args.force,
            data_folder=args.data_folder,
            gbfs_url=args.gbfs_url,
            network=args.network,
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
    return (
        load_config(config_path())
        .select_network(args.network)
        .with_overrides(data_folder=args.data_folder, gbfs_url=args.gbfs_url)
    )


def _refresh(args: argparse.Namespace) -> int:
    config = load_config(config_path())
    names = args.network
    if names is None:
        names = (
            [config.network_id]
            if args.gbfs_url
            else [network.identifier for network in config.available_networks]
        )
    names = list(dict.fromkeys(network_id(name) for name in names))
    if args.gbfs_url and len(names) != 1:
        raise ConfigError("--gbfs-url s’applique à un seul réseau à la fois.")
    targets = [
        config.select_network(name).with_overrides(
            data_folder=args.data_folder, gbfs_url=args.gbfs_url
        )
        for name in names
    ]
    failed = False
    with command_log(targets[0].data_folder, args.log_level or config.log_level):
        for target in targets:
            logger.debug("Mise à jour de %s.", target.network_name)
            try:
                updated_at, station_count = refresh_metadata(
                    target.gbfs_url, target.network_folder
                )
            except (GBFSError, OSError) as error:
                logger.error("Erreur pour %s : %s", target.network_name, error)
                failed = True
                continue
            print(
                f"{target.network_name} : {station_count} stations mises à jour le {updated_at:%d/%m/%Y à %H:%M}."
            )
    return int(failed)


def _manage_network(args: argparse.Namespace) -> int:
    path = config_path()
    if args.network_command == "list":
        config = load_config(path)
        for network in config.available_networks:
            marker = "*" if network.identifier == config.network_id else " "
            print(
                f"{marker} {network.identifier} | {network.name} | {network.gbfs_url}"
            )
    elif args.network_command == "add":
        count = register_network(path, args.name, args.url)
        print(f"Réseau {network_id(args.name)} ajouté ({count} stations).")
    else:
        remove = args.network_command == "remove"
        selected = change_network(path, args.name, remove=remove)
        if remove:
            print(f"Réseau {selected} retiré. Ses fichiers locaux sont conservés.")
        else:
            print(f"Réseau par défaut : {selected}.")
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

    print_panel(
        f"{config.network_name} · données du {updated_at:%d/%m/%Y à %H:%M}",
        make_table("État du réseau", ("Indicateur", "Valeur"), summary_rows(feed)),
    )
    return 0


def _station_list(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            stations = fetch_station_information(config.gbfs_url)
        except GBFSError as error:
            logger.error("Erreur : %s", error)
            return 1

    if not stations:
        print("Aucune station trouvée.")
    else:
        print_table(
            "Stations V’Lille",
            ("ID", "Station"),
            (
                (station.station_id, station.name)
                for station in sorted(
                    stations, key=lambda item: (item.name.casefold(), item.station_id)
                )
            ),
        )
    return 0


def _normalize_station_search(value: str) -> str:
    """Retirer les accents en conservant la casse des opérateurs regex."""
    decomposed = unicodedata.normalize("NFD", value)
    return "".join(
        character for character in decomposed if unicodedata.category(character) != "Mn"
    )


def _station_search(args: argparse.Namespace) -> int:
    """Chercher les stations dont le nom correspond à une expression régulière."""
    pattern = _normalize_station_search(args.text)
    try:
        expression = re.compile(pattern, re.IGNORECASE)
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
    if not matches:
        print(f"Aucune station ne correspond à {args.text!r}.")
    else:
        print_table(
            f"Résultats · {args.text}",
            ("ID", "Station"),
            (
                (station.station_id, station.name)
                for station in sorted(
                    matches, key=lambda item: (item.name.casefold(), item.station_id)
                )
            ),
        )
    return 0


def _station_show(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            names, feed = fetch_named_status(config.gbfs_url)
            updated_at = datetime.fromtimestamp(feed.last_updated, tz=PARIS)
        except (ValueError, OSError, OverflowError) as error:
            logger.error("Erreur : %s", error)
            return 1
        station = next(
            (item for item in feed.stations if item.station_id == args.station_id), None
        )
        name = names.get(args.station_id)
        if name is None and station is None:
            logger.error("Erreur : la station %s n'existe pas.", args.station_id)
            return 1

    if station is None:
        details = "Données de disponibilité indisponibles."
    else:
        details = (
            f"Vélos disponibles : {station.bikes}\n"
            f"Places libres : {station.docks}\n"
            f"État : {state_label(station)}"
        )
    print_panel(
        f"{args.station_id} {name or 'Station'} - données du {updated_at:%d/%m/%Y à %H:%M}",
        details,
    )
    return 0


def _favorites(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        try:
            favorites = load_favorites(config.network_folder)
        except FavoritesError as error:
            logger.error("Erreur : %s", error)
            return 1
        if not favorites:
            print(NO_FAVORITES)
            return 0
        try:
            names, feed = fetch_named_status(config.gbfs_url)
        except GBFSError as error:
            logger.error("Erreur : %s", error)
            return 1

    print_table(
        "Stations favorites",
        ("ID", "Station", "Vélos", "Places", "État", "Variation"),
        favorite_rows(favorites, names, feed),
    )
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
            names, feed = fetch_named_status(config.gbfs_url)
            updated_at = datetime.fromtimestamp(feed.last_updated, tz=PARIS)
        except (ValueError, OSError, OverflowError) as error:
            logger.error("Erreur : %s", error)
            return 1

    rows = alert_rows(feed, names, low_bikes, low_docks)
    if not rows:
        print("Aucune alerte.")
    else:
        categories = ("Hors service", "Vides ou presque", "Pleines ou presque")
        counts = {
            category: sum(row[0] == category for row in rows) for category in categories
        }
        print_table(
            f"{config.network_name} · alertes du {updated_at:%d/%m/%Y à %H:%M}",
            ("Catégorie", "ID", "Station / seuil"),
            (
                (f"{category} ({counts[category]})", station_id, details)
                for category, station_id, details in rows
            ),
        )
    return 0


def _dashboard(args: argparse.Namespace) -> int:
    config = _network_config(args)
    interval = config.refresh_seconds if args.refresh is None else args.refresh
    if interval < 60:
        raise ConfigError("--refresh doit être supérieur ou égal à 60 secondes.")
    low_bikes = config.low_bikes if args.low_bikes is None else args.low_bikes
    low_docks = config.low_docks if args.low_docks is None else args.low_docks
    with command_log(config.data_folder, args.log_level or config.log_level):
        return run_dashboard(config, interval, low_bikes=low_bikes, low_docks=low_docks)


def _tui(args: argparse.Namespace) -> int:
    config = _network_config(args)
    interval = config.refresh_seconds if args.refresh is None else args.refresh
    if interval < 60:
        raise ConfigError("--refresh doit être supérieur ou égal à 60 secondes.")
    low_bikes = config.low_bikes if args.low_bikes is None else args.low_bikes
    low_docks = config.low_docks if args.low_docks is None else args.low_docks
    from velo.tui import build_forwarded_args, launch_in_new_terminal, run_tui

    open_new_window = args.new_window or (sys.platform == "win32" and not args.here)
    if open_new_window:
        forwarded = build_forwarded_args(
            refresh=args.refresh,
            low_bikes=args.low_bikes,
            low_docks=args.low_docks,
            network=args.network,
            data_folder=args.data_folder,
            gbfs_url=args.gbfs_url,
            log_level=args.log_level,
        )
        result = launch_in_new_terminal(forwarded)
        print("Interface ILLEVIA ouverte dans une nouvelle fenêtre.")
        return result

    with command_log(
        config.data_folder, args.log_level or config.log_level, console=False
    ):
        return run_tui(config, interval=interval, low_bikes=low_bikes, low_docks=low_docks)


def _format_duration(delta: timedelta) -> str:
    total_seconds = int(delta.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if not (hours or minutes):
        return f"{seconds}s"
    duration = f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"
    if seconds:
        duration += f" {seconds:02d}s"
    return duration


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
        releves = read_history(config.network_folder / "history")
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
    print_table(
        "Périodes de collecte",
        ("Période", "Début", "Fin", "Durée", "Relevés"),
        (
            (
                f"Période {period.number}",
                period.start.strftime("%d/%m/%Y %H:%M:%S"),
                period.end.strftime("%d/%m/%Y %H:%M:%S"),
                _format_duration(period.duration),
                period.count,
            )
            for period in filtered
        ),
    )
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
        all_releves = read_history(config.network_folder / "history")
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

        interruptions = count_query_interruptions(selected, filters)
        if interruptions:
            plural_i = "s" if interruptions > 1 else ""
            logger.warning(
                "Avertissement : la sélection comporte %d interruption%s dans les créneaux demandés.",
                interruptions,
                plural_i,
            )
        rows = run_query(selected, metrics, group_by=args.group_by, top=args.top)
        if args.plot and len(rows) < 2:
            logger.warning(
                "Avertissement : le graphique requiert au moins deux groupes. "
                "Utilisez --by et laissez au moins deux résultats."
            )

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
    if args.plot and len(rows) >= 2:
        print(query_plot(rows, metrics, station_names))
        return 0
    if args.group_by is None:
        print_table(
            "Résultats",
            ("Métrique", "Valeur"),
            (
                (metric, format_metric_value(metric, rows[0].metrics[metric]))
                for metric in metrics
            ),
        )
    else:
        table_rows = []
        for row in rows:
            label = row.label
            if args.group_by == "station":
                name = station_names.get(str(row.key))
                if name is not None:
                    label = f"{row.key} ({name})"
            table_rows.append(
                (
                    label,
                    row.observation_count,
                    *(
                        format_metric_value(metric, row.metrics[metric])
                        for metric in metrics
                    ),
                )
            )
        print_table(
            "Résultats par " + args.group_by,
            ("Groupe", "Observations", *metrics),
            table_rows,
        )
    return 0


def _map(args: argparse.Namespace) -> int:
    config = _network_config(args)
    with command_log(config.data_folder, args.log_level or config.log_level):
        if args.metric in METRICS:
            releves = read_history(config.network_folder / "history")
            if not releves:
                raise ConfigError(
                    "Historique vide. Lancez velo collect avant cet export."
                )
            stations = load_stations(config.network_folder)
            rows = run_query(releves, (args.metric,), group_by="station")
            values = {str(row.key): row.metrics[args.metric] for row in rows}
        else:
            stations = fetch_station_information(config.gbfs_url)
            feed = fetch_station_status(config.gbfs_url)
            values = {
                station.station_id: station.bikes
                if args.metric == "bikes"
                else station.docks
                for station in feed.stations
            }
    content = station_geojson(stations, values, args.metric)
    if args.output is None:
        print(content)
    else:
        try:
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(content + "\n")
        except FileExistsError as error:
            raise ConfigError(f"Le fichier {args.output} existe déjà.") from error
        print(f"Carte exportée dans {args.output}.")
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
        raise argparse.ArgumentTypeError("entier positif ou nul attendu.")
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


def _add_network_options(
    parser: argparse.ArgumentParser, *, multiple: bool = False
) -> None:
    parser.add_argument(
        "--network",
        metavar="NOM",
        nargs="+" if multiple else None,
        help="Réseaux à actualiser (défaut : tous)."
        if multiple
        else "Réseau utilisé pour cette exécution.",
    )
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
        help='Borne de début (AAAA-MM-JJ ou "AAAA-MM-JJ HH:MM").',
    )
    query_parser.add_argument(
        "--to",
        dest="date_to",
        type=parse_time_bound,
        metavar="DATE_HEURE",
        help='Borne de fin (AAAA-MM-JJ ou "AAAA-MM-JJ HH:MM").',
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
    query_parser.add_argument(
        "--plot",
        action="store_true",
        help="Tracer les groupes sous forme de barres dans le terminal.",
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

    station_show_help = "Consulter une station par son identifiant."
    station_show_parser = station_subparsers.add_parser(
        "show", help=station_show_help, description=station_show_help
    )
    station_show_parser.add_argument("station_id", type=_non_empty_text, metavar="ID")
    station_show_parser.set_defaults(handler=_station_show)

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
    alerts_parser.set_defaults(handler=_alerts)

    dashboard_help = "Afficher le tableau de bord en temps réel."
    dashboard_parser = subparsers.add_parser(
        "dashboard", help=dashboard_help, description=dashboard_help
    )
    dashboard_parser.add_argument(
        "--refresh",
        type=_non_negative_int,
        metavar="SECONDES",
        help="Intervalle de rafraîchissement (60 s minimum).",
    )
    dashboard_parser.set_defaults(handler=_dashboard)

    network_parser = subparsers.add_parser("network", help="Gérer les réseaux GBFS.")
    network_commands = network_parser.add_subparsers(
        dest="network_command", required=True
    )
    network_commands.add_parser(
        "list", help="Lister les réseaux et indiquer le réseau par défaut."
    )
    network_add = network_commands.add_parser("add", help="Ajouter un réseau GBFS.")
    network_add.add_argument("name", metavar="NOM")
    network_add.add_argument("url", metavar="URL")
    network_remove = network_commands.add_parser(
        "remove", help="Retirer un réseau du registre."
    )
    network_remove.add_argument("name", metavar="NOM")
    network_default = network_commands.add_parser(
        "default", help="Choisir le réseau par défaut."
    )
    network_default.add_argument("name", metavar="NOM")
    network_parser.set_defaults(handler=_manage_network)

    map_parser = subparsers.add_parser("map", help="Exporter les stations en GeoJSON.")
    map_parser.add_argument(
        "--metric",
        choices=MAP_METRICS,
        default="bikes",
        help="Métrique utilisée pour colorer les stations (défaut : bikes).",
    )
    map_parser.add_argument(
        "--output",
        type=Path,
        metavar="FICHIER",
        help="Écrire dans un nouveau fichier au lieu du terminal.",
    )
    map_parser.set_defaults(handler=_map)

    tui_help = "Lancer l’interface terminal interactive (TUI)."
    tui_parser = subparsers.add_parser(
        "tui", help=tui_help, description=tui_help
    )
    tui_parser.add_argument(
        "--refresh",
        type=_non_negative_int,
        metavar="SECONDES",
        help="Intervalle de rafraîchissement (60 s minimum).",
    )
    tui_window = tui_parser.add_mutually_exclusive_group()
    tui_window.add_argument(
        "--here",
        action="store_true",
        help="Exécuter le TUI dans le terminal courant.",
    )
    tui_window.add_argument(
        "--new-window",
        action="store_true",
        help="Ouvrir le TUI dans une nouvelle fenêtre de terminal.",
    )
    tui_parser.set_defaults(handler=_tui)

    for parser_with_alerts in (alerts_parser, dashboard_parser, tui_parser):
        parser_with_alerts.add_argument(
            "--low-bikes",
            type=_non_negative_int,
            metavar="N",
            help="Seuil inclusif de vélos disponibles (défaut : configuration).",
        )
        parser_with_alerts.add_argument(
            "--low-docks",
            type=_non_negative_int,
            metavar="N",
            help="Seuil inclusif de places libres (défaut : configuration).",
        )

    for command_parser in (
        init_parser,
        collect_parser,
        history_parser,
        query_parser,
        status_parser,
        station_list_parser,
        station_search_parser,
        station_show_parser,
        favorites_parser,
        favorites_add_parser,
        favorites_remove_parser,
        alerts_parser,
        dashboard_parser,
        map_parser,
        tui_parser,
    ):
        _add_network_options(command_parser)
    _add_network_options(refresh_parser, multiple=True)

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
