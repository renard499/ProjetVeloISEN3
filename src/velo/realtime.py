"""Affichage partagé des commandes de suivi en temps réel."""

import logging
import os
import sys
from datetime import datetime
from math import ceil
from time import monotonic, sleep

from rich.console import Group, RenderableType

from velo.collect import PARIS
from velo.config import Config
from velo.display import make_table, print_renderable
from velo.favorites_store import load_favorites
from velo.gbfs import fetch_station_information, fetch_station_status
from velo.station_status import (
    StationState,
    StationStatus,
    StationStatusFeed,
    summarize,
)

logger = logging.getLogger(__name__)
NO_FAVORITES = "Aucun favori. Ajoutez une station avec `velo favorites add <id>`."


def fetch_named_status(url: str) -> tuple[dict[str, str], StationStatusFeed]:
    """Récupérer les noms des stations et un seul relevé de leur état."""
    stations = fetch_station_information(url)
    return {
        station.station_id: station.name for station in stations
    }, fetch_station_status(url)


def summary_lines(feed: StationStatusFeed) -> list[str]:
    """Afficher les statistiques communes à status et dashboard."""
    summary = summarize(feed)
    return [
        (
            f"Stations en service {summary.in_service} / {summary.station_count} "
            f"hors service {summary.out_of_service}"
        ),
        f"vides {summary.empty} pleines {summary.full}",
        f"Vélos disponibles {summary.bikes} places libres {summary.docks}",
        f"Taux de remplissage {summary.fill_rate:.0f} %",
    ]


def summary_rows(feed: StationStatusFeed) -> list[tuple[str, str]]:
    """Préparer les statistiques pour les sorties tabulaires."""
    summary = summarize(feed)
    return [
        ("Stations en service", f"{summary.in_service} / {summary.station_count}"),
        ("Hors service", str(summary.out_of_service)),
        ("Vides", str(summary.empty)),
        ("Pleines", str(summary.full)),
        ("Vélos disponibles", str(summary.bikes)),
        ("Places libres", str(summary.docks)),
        ("Taux de remplissage", f"{summary.fill_rate:.0f} %"),
    ]


def state_label(station: StationStatus) -> str:
    """Donner le libellé de l’état fonctionnel d’une station."""
    return {
        StationState.OUT_OF_SERVICE: "Hors service",
        StationState.EMPTY: "Vide",
        StationState.FULL: "Pleine",
        StationState.AVAILABLE: "En service",
    }[station.state()]


def favorite_rows(
    favorites: tuple[str, ...],
    names: dict[str, str],
    feed: StationStatusFeed,
    previous: StationStatusFeed | None = None,
) -> list[tuple[str, str, str, str, str, str]]:
    """Préparer les lignes de favoris et leurs variations éventuelles."""
    states = {station.station_id: station for station in feed.stations}
    old_states = (
        {station.station_id: station for station in previous.stations}
        if previous
        else {}
    )
    rows = []
    for station_id in favorites:
        station = states.get(station_id)
        if station is None:
            rows.append(
                (
                    station_id,
                    names.get(station_id, station_id),
                    "—",
                    "—",
                    "Indisponible",
                    "—",
                )
            )
            continue
        old = old_states.get(station_id)
        change = (
            f"Vélos {station.bikes - old.bikes:+d}, places {station.docks - old.docks:+d}"
            if old is not None
            else "—"
        )
        rows.append(
            (
                station_id,
                names.get(station_id, station_id),
                str(station.bikes),
                str(station.docks),
                state_label(station),
                change,
            )
        )
    return rows


def favorite_lines(
    favorites: tuple[str, ...],
    names: dict[str, str],
    feed: StationStatusFeed,
    previous: StationStatusFeed | None = None,
) -> list[str]:
    """Afficher les favoris et, si connu, leur écart avec le relevé précédent."""
    if not favorites:
        return [NO_FAVORITES]

    lines = ["ID Station Vélos Places État"]
    for station_id, name, bikes, docks, state, change in favorite_rows(
        favorites, names, feed, previous
    ):
        line = f"{station_id} {name} {bikes} {docks} {state}"
        if change != "—":
            line += f" ({change.lower()})"
        lines.append(line)
    return lines


def alert_rows(
    feed: StationStatusFeed, names: dict[str, str], low_bikes: int, low_docks: int
) -> list[tuple[str, str, str]]:
    """Préparer les stations à signaler, classées par type d’alerte."""
    rows = []
    for station in feed.stations:
        label = names.get(station.station_id, station.station_id)
        if not station.is_in_service:
            rows.append(("Hors service", station.station_id, label))
        elif station.bikes <= low_bikes:
            rows.append(
                (
                    "Vides ou presque",
                    station.station_id,
                    f"{label} ({station.bikes} vélos)",
                )
            )
        if station.is_in_service and station.docks <= low_docks:
            rows.append(
                (
                    "Pleines ou presque",
                    station.station_id,
                    f"{label} ({station.docks} places)",
                )
            )
    return rows


def alert_lines(
    feed: StationStatusFeed, names: dict[str, str], low_bikes: int, low_docks: int
) -> list[str]:
    """Afficher les trois groupes d’alertes aux seuils inclusifs."""
    grouped = {
        category: []
        for category in ("Hors service", "Vides ou presque", "Pleines ou presque")
    }
    for category, station_id, details in alert_rows(feed, names, low_bikes, low_docks):
        grouped[category].append(f"{station_id} {details}")

    lines = []
    for category, stations in grouped.items():
        lines.append(f"{category} ({len(stations)})")
        lines.extend(f"  {station}" for station in stations)
    if not any(grouped.values()):
        lines.append("Aucune alerte.")
    return lines


def run_dashboard(
    config: Config, interval: int, *, low_bikes: int, low_docks: int
) -> int:
    """Rafraîchir l’affichage jusqu’à Ctrl+C, en gardant le dernier relevé valide."""
    interactive = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    previous = None
    dashboard_view: RenderableType = Group(
        config.network_name, "Aucun relevé disponible."
    )
    try:
        while True:
            deadline = monotonic() + interval
            warning = None
            try:
                names, feed = fetch_named_status(config.gbfs_url)
                updated_at = datetime.fromtimestamp(feed.last_updated, tz=PARIS)
            except (ValueError, OSError, OverflowError) as error:
                warning = f"Avertissement : mise à jour impossible ({error})."
                logger.warning("%s", warning)
            else:
                favorites = load_favorites(config.network_folder)
                summary_table = make_table(
                    "Réseau", ("Indicateur", "Valeur"), summary_rows(feed)
                )
                favorites_table = make_table(
                    "Favoris",
                    ("ID", "Station", "Vélos", "Places", "État", "Variation"),
                    favorite_rows(favorites, names, feed, previous),
                )
                alerts = alert_rows(feed, names, low_bikes, low_docks)
                alerts_view = (
                    make_table(
                        "Alertes", ("Catégorie", "ID", "Station / seuil"), alerts
                    )
                    if alerts
                    else "Aucune alerte."
                )
                dashboard_view = Group(
                    f"{config.network_name} · données du {updated_at:%d/%m/%Y à %H:%M}",
                    summary_table,
                    favorites_table,
                    alerts_view,
                )
                previous = feed

            if interactive:
                print("\x1b[2J\x1b[H", end="")
            print_renderable(dashboard_view)
            if warning:
                print(warning)
            if not interactive:
                print(
                    f"Prochaine mise à jour dans {ceil(max(0, deadline - monotonic()))} s.",
                    flush=True,
                )
            while (remaining := deadline - monotonic()) > 0:
                if interactive:
                    print(
                        f"\rProchaine mise à jour dans {ceil(remaining)} s.\x1b[K",
                        end="",
                        flush=True,
                    )
                sleep(min(remaining, 1 if interactive else 3600))
    except KeyboardInterrupt:
        print("\nTableau de bord arrêté.")
        return 130
