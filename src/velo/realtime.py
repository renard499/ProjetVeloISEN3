"""Affichage partagé des commandes de suivi en temps réel."""

import logging
import os
import sys
from datetime import datetime
from math import ceil
from time import monotonic, sleep

from velo.collect import PARIS
from velo.config import Config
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


def state_label(station: StationStatus) -> str:
    """Donner le libellé de l’état fonctionnel d’une station."""
    return {
        StationState.OUT_OF_SERVICE: "Hors service",
        StationState.EMPTY: "Vide",
        StationState.FULL: "Pleine",
        StationState.AVAILABLE: "En service",
    }[station.state()]


def favorite_lines(
    favorites: tuple[str, ...],
    names: dict[str, str],
    feed: StationStatusFeed,
    previous: StationStatusFeed | None = None,
) -> list[str]:
    """Afficher les favoris et, si connu, leur écart avec le relevé précédent."""
    if not favorites:
        return [NO_FAVORITES]

    states = {station.station_id: station for station in feed.stations}
    old_states = (
        {station.station_id: station for station in previous.stations}
        if previous
        else {}
    )
    lines = ["ID Station Vélos Places État"]
    for station_id in favorites:
        name = names.get(station_id, station_id)
        station = states.get(station_id)
        if station is None:
            lines.append(f"{station_id} {name} données indisponibles")
            continue
        line = f"{station_id} {name} {station.bikes} {station.docks} {state_label(station)}"
        old = old_states.get(station_id)
        if old is not None:
            line += f" (vélos {station.bikes - old.bikes:+d}, places {station.docks - old.docks:+d})"
        lines.append(line)
    return lines


def alert_lines(
    feed: StationStatusFeed, names: dict[str, str], low_bikes: int, low_docks: int
) -> list[str]:
    """Afficher les trois groupes d’alertes aux seuils inclusifs."""
    out_of_service: list[str] = []
    low_bike_stations: list[str] = []
    low_dock_stations: list[str] = []
    for station in feed.stations:
        label = (
            f"{station.station_id} {names.get(station.station_id, station.station_id)}"
        )
        if not station.is_in_service:
            out_of_service.append(label)
            continue
        if station.bikes <= low_bikes:
            low_bike_stations.append(f"{label} ({station.bikes} vélos)")
        if station.docks <= low_docks:
            low_dock_stations.append(f"{label} ({station.docks} places)")
    lines = []
    for title, stations in (
        ("Hors service", out_of_service),
        ("Vides ou presque", low_bike_stations),
        ("Pleines ou presque", low_dock_stations),
    ):
        lines.append(f"{title} ({len(stations)})")
        lines.extend(f"  {station}" for station in stations)
    if not (out_of_service or low_bike_stations or low_dock_stations):
        lines.append("Aucune alerte.")
    return lines


def run_dashboard(
    config: Config, interval: int, *, low_bikes: int, low_docks: int
) -> int:
    """Rafraîchir l’affichage jusqu’à Ctrl+C, en gardant le dernier relevé valide."""
    interactive = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
    previous = None
    frame = [config.network_name, "Aucun relevé disponible."]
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
                frame = [
                    f"{config.network_name} - données du {updated_at:%d/%m/%Y à %H:%M}",
                    *summary_lines(feed),
                    "",
                    "Favoris",
                    *favorite_lines(favorites, names, feed, previous),
                    "",
                    "Alertes",
                    *alert_lines(feed, names, low_bikes, low_docks),
                ]
                previous = feed

            if interactive:
                print("\x1b[2J\x1b[H", end="")
            print(*frame, sep="\n")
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
