"""Collecte des relevés GBFS dans l’historique CSV."""

import csv
import logging
from datetime import datetime
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time
from zoneinfo import ZoneInfo

from filelock import FileLock

from velo.config import Config, ConfigError
from velo.gbfs import GBFSError, fetch_station_status
from velo.station_status import StationStatusFeed

CSV_FIELDS = (
    "timestamp",
    "station_id",
    "bikes",
    "docks",
    "is_installed",
    "is_renting",
    "is_returning",
    "last_reported",
)
PARIS = ZoneInfo("Europe/Paris")
logger = logging.getLogger(__name__)


def run_collection(
    config: Config,
    *,
    interval: int,
    duration: int | None,
    until: datetime | None,
    once: bool,
) -> tuple[int, int]:
    """Collecter selon les options et retourner le nombre de relevés et le code de sortie."""
    started = monotonic()
    deadline = float("inf")
    if duration is not None:
        deadline = started + duration
    if until is not None:
        remaining = until.timestamp() - time()
        if remaining <= 0:
            raise ConfigError("--until doit indiquer une date et une heure futures.")
        deadline = started + remaining

    history = config.network_folder / "history"
    next_read = started
    total = 0
    valid_snapshot = False
    try:
        while (now := monotonic()) < deadline:
            if now < next_read:
                sleep(min(next_read - now, deadline - now, 3600))
                continue
            next_read = now + interval
            try:
                feed = fetch_station_status(config.gbfs_url)
                path, saved = save_snapshot(history, feed)
            except GBFSError as error:
                if once:
                    logger.error("Erreur : %s", error)
                    return total, 1
                logger.warning(
                    "Avertissement : %s Nouvel essai au prochain intervalle.", error
                )
            else:
                valid_snapshot = True
                if saved:
                    total += 1
                    logger.info(
                        "Relevé de %d stations enregistré dans %s.",
                        len(feed.stations),
                        path,
                    )
                else:
                    logger.info("Relevé déjà enregistré dans %s.", path)
                if once:
                    break
    except KeyboardInterrupt:
        logger.warning("Collecte interrompue.")
        return total, 130
    except (OSError, OverflowError, UnicodeError) as error:
        logger.error("Erreur pendant la collecte : %s", error)
        return total, 1
    if not valid_snapshot:
        logger.error("Erreur : aucun relevé valide reçu pendant la collecte.")
        return total, 1
    return total, 0


def _local_datetime(timestamp: int) -> datetime:
    try:
        return datetime.fromtimestamp(timestamp, tz=PARIS)
    except (OSError, OverflowError, ValueError) as error:
        raise GBFSError(f"Horodatage GBFS invalide ({timestamp}).") from error


def save_snapshot(history: Path, feed: StationStatusFeed) -> tuple[Path, bool]:
    """Enregistrer un relevé sous sa date locale, une fois par horodatage GBFS."""
    if not feed.stations or len(
        {station.station_id for station in feed.stations}
    ) != len(feed.stations):
        raise GBFSError("Le relevé est vide ou contient des stations en double.")
    date = _local_datetime(feed.last_updated)
    timestamp = date.isoformat()
    rows = [
        (
            timestamp,
            station.station_id,
            station.bikes,
            station.docks,
            str(station.is_installed).lower(),
            str(station.is_renting).lower(),
            str(station.is_returning).lower(),
            _local_datetime(station.last_reported).isoformat()
            if station.last_reported is not None
            else "",
        )
        for station in feed.stations
    ]

    history.mkdir(parents=True, exist_ok=True)
    path = history / f"{date.date()}.csv"
    with FileLock(str(path) + ".lock", timeout=10):
        existing = path.exists() and path.stat().st_size > 0
        if existing:
            with path.open(encoding="utf-8", newline="") as stream:
                reader = csv.reader(stream)
                if tuple(next(reader, ())) != CSV_FIELDS:
                    raise OSError(f"En-tête CSV invalide dans {path.name}.")
                if any(row and row[0] == timestamp for row in reader):
                    return path, False

        with TemporaryDirectory(dir=history) as temp:
            staged = Path(temp) / path.name
            if existing:
                copyfile(path, staged)
                with staged.open("rb+") as stream:
                    stream.seek(-1, 2)
                    if stream.read(1) not in (b"\r", b"\n"):
                        stream.write(b"\n")
            with staged.open("a", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                if not existing:
                    writer.writerow(CSV_FIELDS)
                writer.writerows(rows)
            staged.replace(path)
    return path, True
