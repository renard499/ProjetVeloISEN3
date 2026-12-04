"""Lecture et calculs sur le flux GBFS ``station_status``."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class StationStatusError(ValueError):
    """Le contenu du flux station_status est invalide."""


class StationState(StrEnum):
    """État fonctionnel d'une station."""

    IN_SERVICE = "in_service"
    OUT_OF_SERVICE = "out_of_service"
    EMPTY = "empty"
    FULL = "full"
    AVAILABLE = "available"


@dataclass(frozen=True)
class StationStatus:
    """État courant d'une station fourni par GBFS."""

    station_id: str
    bikes: int
    docks: int
    is_installed: bool
    is_renting: bool
    is_returning: bool
    last_reported: int | None = None

    @property
    def is_in_service(self) -> bool:
        """Indiquer si la station est installée et utilisable."""
        return self.is_installed and self.is_renting and self.is_returning

    def state(self) -> StationState:
        """Classer la station sans appliquer les seuils d'alerte."""
        if not self.is_in_service:
            return StationState.OUT_OF_SERVICE
        if self.bikes == 0:
            return StationState.EMPTY
        if self.docks == 0:
            return StationState.FULL
        return StationState.AVAILABLE


@dataclass(frozen=True)
class StationStatusFeed:
    """Flux station_status validé et converti en objets Python."""

    last_updated: int
    stations: tuple[StationStatus, ...]


@dataclass(frozen=True)
class NetworkSummary:
    """Statistiques calculées à partir des stations en temps réel."""

    station_count: int
    in_service: int
    out_of_service: int
    empty: int
    full: int
    bikes: int
    docks: int
    fill_rate: float


def parse_station_status(payload: object) -> StationStatusFeed:
    """Valider et convertir un document JSON GBFS station_status."""
    root = _mapping(payload, "la réponse GBFS")
    last_updated = _non_negative_int(root.get("last_updated"), "last_updated")
    data = _mapping(root.get("data"), "data")
    raw_stations = data.get("stations")
    if not isinstance(raw_stations, list):
        raise StationStatusError("data.stations doit être une liste.")

    stations = tuple(_parse_station(item, index) for index, item in enumerate(raw_stations))
    return StationStatusFeed(last_updated=last_updated, stations=stations)


def summarize(feed: StationStatusFeed) -> NetworkSummary:
    """Calculer les statistiques du réseau."""
    in_service = sum(station.is_in_service for station in feed.stations)
    out_of_service = len(feed.stations) - in_service
    empty = sum(station.state() is StationState.EMPTY for station in feed.stations)
    full = sum(station.state() is StationState.FULL for station in feed.stations)
    bikes = sum(station.bikes for station in feed.stations)
    docks = sum(station.docks for station in feed.stations)
    capacity = bikes + docks
    fill_rate = bikes / capacity * 100 if capacity else 0.0
    return NetworkSummary(
        station_count=len(feed.stations),
        in_service=in_service,
        out_of_service=out_of_service,
        empty=empty,
        full=full,
        bikes=bikes,
        docks=docks,
        fill_rate=fill_rate,
    )


def _parse_station(value: object, index: int) -> StationStatus:
    item = _mapping(value, f"data.stations[{index}]")
    station_id = item.get("station_id")
    if not isinstance(station_id, (str, int)) or isinstance(station_id, bool):
        raise StationStatusError(
            f"data.stations[{index}].station_id doit être un texte ou un entier."
        )
    return StationStatus(
        station_id=str(station_id),
        bikes=_non_negative_int(
            item.get("num_bikes_available"),
            f"data.stations[{index}].num_bikes_available",
        ),
        docks=_non_negative_int(
            item.get("num_docks_available"),
            f"data.stations[{index}].num_docks_available",
        ),
        is_installed=_boolean(item.get("is_installed"), f"data.stations[{index}].is_installed"),
        is_renting=_boolean(item.get("is_renting"), f"data.stations[{index}].is_renting"),
        is_returning=_boolean(
            item.get("is_returning"), f"data.stations[{index}].is_returning"
        ),
        last_reported=_optional_non_negative_int(
            item.get("last_reported"), f"data.stations[{index}].last_reported"
        ),
    )


def _mapping(value: object, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StationStatusError(f"{name} doit être un objet JSON.")
    return value


def _non_negative_int(value: object, name: str) -> int:
    if type(value) is not int or value < 0:
        raise StationStatusError(f"{name} doit être un entier positif ou nul.")
    return value


def _optional_non_negative_int(value: object, name: str) -> int | None:
    if value is None:
        return None
    return _non_negative_int(value, name)


def _boolean(value: object, name: str) -> bool:
    if type(value) is bool:
        return value
    # Certains flux GBFS, dont Citi Bike, publient ces indicateurs avec 0 et 1.
    if type(value) is int and value in (0, 1):
        return bool(value)
    raise StationStatusError(f"{name} doit être un booléen ou valoir 0 ou 1.")
