"""Téléchargement et découverte des flux GBFS."""

import json
from dataclasses import dataclass
from urllib.error import URLError
from urllib.request import Request, urlopen


class GbfsError(RuntimeError):
    """Erreur lors de l'accès ou de la validation des flux GBFS."""


@dataclass(frozen=True)
class StationInformation:
    """Informations descriptives d'une station."""

    station_id: str
    name: str


def fetch_json(url: str, *, timeout: float = 15.0) -> object:
    """Télécharger un document JSON depuis une URL."""
    try:
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "VeloISEN3/0.1 (GBFS client)",
            },
        )
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GbfsError(f"Impossible de lire le flux GBFS {url}: {error}") from error


def discover_feed_urls(discovery_url: str) -> dict[str, str]:
    """Découvrir les URL des flux à partir du document gbfs.json."""
    payload = fetch_json(discovery_url)
    if not isinstance(payload, dict):
        raise GbfsError("Le document de découverte GBFS doit être un objet JSON.")

    data = payload.get("data")
    if not isinstance(data, dict):
        raise GbfsError("Le document de découverte GBFS ne contient pas data.")

    urls: dict[str, str] = {}
    locale_feeds = data.get("feeds")
    if isinstance(locale_feeds, list):
        _add_feeds(locale_feeds, urls)
    else:
        for locale_data in data.values():
            if isinstance(locale_data, dict):
                feeds = locale_data.get("feeds")
                if isinstance(feeds, list):
                    _add_feeds(feeds, urls)

    if not urls:
        raise GbfsError("Aucun flux valide trouvé dans le document de découverte GBFS.")
    return urls


def fetch_station_status(discovery_url: str) -> object:
    """Télécharger le flux station_status découvert depuis gbfs.json."""
    urls = discover_feed_urls(discovery_url)
    try:
        status_url = urls["station_status"]
    except KeyError as error:
        raise GbfsError("Le flux station_status est absent de gbfs.json.") from error
    return fetch_json(status_url)


def fetch_station_information(discovery_url: str) -> tuple[StationInformation, ...]:
    """Télécharger et valider le flux station_information."""
    urls = discover_feed_urls(discovery_url)
    try:
        information_url = urls["station_information"]
    except KeyError as error:
        raise GbfsError("Le flux station_information est absent de gbfs.json.") from error

    payload = fetch_json(information_url)
    if not isinstance(payload, dict):
        raise GbfsError("Le flux station_information doit être un objet JSON.")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("stations"), list):
        raise GbfsError("Le flux station_information ne contient pas data.stations.")

    stations: list[StationInformation] = []
    for index, value in enumerate(data["stations"]):
        if not isinstance(value, dict):
            raise GbfsError(f"La station {index} de station_information est invalide.")
        station_id = value.get("station_id")
        name = value.get("name")
        if (
            not isinstance(station_id, (str, int))
            or isinstance(station_id, bool)
            or not isinstance(name, str)
        ):
            raise GbfsError(
                f"La station {index} doit avoir un station_id et un nom valides."
            )
        stations.append(StationInformation(str(station_id), name))
    return tuple(stations)


def _add_feeds(values: list[object], urls: dict[str, str]) -> None:
    """Ajouter les entrées de flux valides à l'index nom → URL."""
    for value in values:
        if not isinstance(value, dict):
            continue
        name = value.get("name")
        url = value.get("url")
        if isinstance(name, str) and isinstance(url, str):
            urls[name] = url
