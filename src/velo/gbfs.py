"""Découverte, téléchargement et lecture des données GBFS 2.x."""

import json
from dataclasses import dataclass
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from filelock import FileLock

from velo.station_status import (
    StationStatusError,
    StationStatusFeed,
    parse_station_status,
)

METADATA_FEEDS = ("system_information", "station_information", "vehicle_types")


class GBFSError(ValueError):
    """Flux GBFS indisponible ou invalide."""


@dataclass(frozen=True)
class Station:
    """Station décrite par le flux des métadonnées."""

    station_id: str
    name: str
    latitude: float
    longitude: float


def _object(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise GBFSError(f"{field} doit être un objet JSON.")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GBFSError(f"{field} doit être un texte non vide.")
    return value


def _rows(value: object, field: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise GBFSError(f"{field} doit être une liste.")
    return [_object(item, f"{field}[{index}]") for index, item in enumerate(value)]


def _data(payload: object) -> dict[str, object]:
    return _object(_object(payload, "la réponse GBFS").get("data"), "data")


def _download(url: str, name: str) -> object:
    request = Request(
        url, headers={"User-Agent": "ProjetVeloISEN3/0.1", "Accept": "application/json"}
    )
    try:
        with urlopen(request, timeout=10) as response:
            return json.load(response)
    except (OSError, HTTPException, ValueError) as error:
        raise GBFSError(f"Impossible de lire le flux {name} ({error}).") from error


def _discover(url: str) -> dict[str, str]:
    data = _data(_download(url, "gbfs.json"))
    if not data:
        raise GBFSError("gbfs.json ne contient aucun flux.")
    language = data.get("fr", next(iter(data.values())))
    feeds = _rows(_object(language, "data.langue").get("feeds"), "data.langue.feeds")
    urls = {}
    for feed in feeds:
        name = _text(feed.get("name"), "feeds.name")
        address = _text(feed.get("url"), f"{name}.url")
        try:
            parsed = urlsplit(address)
            _ = parsed.port
        except ValueError as error:
            raise GBFSError(f"URL invalide pour le flux {name}.") from error
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise GBFSError(f"URL HTTP ou HTTPS attendue pour le flux {name}.")
        urls[name] = address
    return urls


def _fetch(urls: dict[str, str], name: str) -> object:
    if name not in urls:
        raise GBFSError(f"Le flux {name} est absent de gbfs.json.")
    return _download(urls[name], name)


def _coordinates(value: object, field: str, limit: int) -> float:
    if type(value) not in (int, float) or not -limit <= value <= limit:
        raise GBFSError(f"{field} doit être une coordonnée valide.")
    return float(value)


def _stations(payload: object) -> tuple[Station, ...]:
    stations = {}
    for row in _rows(_data(payload).get("stations"), "data.stations"):
        raw_id = row.get("station_id")
        station_id = str(raw_id) if type(raw_id) is int else _text(raw_id, "station_id")
        if station_id in stations:
            raise GBFSError(f"Identifiant de station en double ({station_id}).")
        stations[station_id] = Station(
            station_id,
            _text(row.get("name"), "station.name"),
            _coordinates(row.get("lat"), "station.lat", 90),
            _coordinates(row.get("lon"), "station.lon", 180),
        )
    return tuple(stations.values())


def load_stations(folder: Path) -> tuple[Station, ...]:
    """Lire les stations du cache local."""
    path = folder / "station_information.json"
    try:
        return _stations(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        raise GBFSError(
            f"Cache des stations illisible. Lancez velo refresh. ({error})"
        ) from error


def metadata_stale(folder: Path, max_age_days: int) -> bool:
    """Indiquer si un fichier de métadonnées est absent ou trop ancien."""
    cutoff = time() - max_age_days * 86_400
    try:
        return any(
            (folder / f"{name}.json").stat().st_mtime < cutoff
            for name in METADATA_FEEDS
        )
    except FileNotFoundError:
        return True


def refresh_metadata(url: str, folder: Path) -> tuple[datetime, int]:
    """Valider les trois flux de métadonnées avant de mettre le cache à jour."""
    urls = _discover(url)
    documents = {name: _fetch(urls, name) for name in METADATA_FEEDS}
    count = len(_stations(documents["station_information"]))
    system = _data(documents["system_information"])
    for field in ("name", "system_id", "timezone"):
        _text(system.get(field), f"system_information.{field}")
    for row in _rows(
        _data(documents["vehicle_types"]).get("vehicle_types"), "data.vehicle_types"
    ):
        for field in ("vehicle_type_id", "form_factor", "propulsion_type"):
            _text(row.get(field), f"vehicle_types.{field}")

    folder.mkdir(parents=True, exist_ok=True)
    with (
        FileLock(str(folder / ".metadata.lock"), timeout=10),
        TemporaryDirectory(dir=folder) as temp,
    ):
        for name, document in documents.items():
            path = Path(temp) / f"{name}.json"
            path.write_text(
                json.dumps(document, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        for path in Path(temp).iterdir():
            path.replace(folder / path.name)
    return datetime.now().astimezone(), count


def fetch_station_information(url: str) -> tuple[Station, ...]:
    """Télécharger les informations des stations et valider leur format."""
    return _stations(_fetch(_discover(url), "station_information"))


def fetch_station_status(url: str) -> StationStatusFeed:
    """Télécharger et convertir l’état actuel des stations."""
    payload = _fetch(_discover(url), "station_status")
    try:
        return parse_station_status(payload)
    except StationStatusError as error:
        raise GBFSError(f"Flux station_status invalide ({error})") from error
