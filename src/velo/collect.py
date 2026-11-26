"""Écriture des relevés GBFS dans l’historique CSV."""

import csv
from datetime import datetime
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from filelock import FileLock

from velo.gbfs import GBFSError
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


def _local_datetime(timestamp: int) -> datetime:
    try:
        return datetime.fromtimestamp(timestamp, tz=ZoneInfo("Europe/Paris"))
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
