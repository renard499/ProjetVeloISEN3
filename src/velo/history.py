"""Lecture, validation et reconstitution des relevés CSV journaliers."""

import csv
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

CSV_COLUMNS: tuple[str, ...] = (
    "timestamp",
    "station_id",
    "bikes",
    "docks",
    "is_installed",
    "is_renting",
    "is_returning",
    "last_reported",
)


@dataclass(frozen=True)
class StationRecord:

    timestamp: datetime
    station_id: str
    bikes: int
    docks: int
    is_installed: bool
    is_renting: bool
    is_returning: bool
    last_reported: datetime | None = None

    @property
    def is_in_service(self) -> bool:
        return self.is_installed and (self.is_renting or self.is_returning)

    @property
    def is_empty(self) -> bool:
        return self.bikes == 0

    @property
    def is_full(self) -> bool:
        return self.docks == 0


@dataclass(frozen=True)
class Releve:

    timestamp: datetime
    stations: dict[str, StationRecord]

    def __len__(self) -> int:
        return len(self.stations)

    def __getitem__(self, station_id: str) -> StationRecord:
        return self.stations[station_id]

    def __contains__(self, station_id: object) -> bool:
        return station_id in self.stations

    @property
    def total_bikes(self) -> int:
        return sum(s.bikes for s in self.stations.values())

    @property
    def total_docks(self) -> int:
        return sum(s.docks for s in self.stations.values())


def get_history_folder(data_folder: Path, network: str = "vlille") -> Path:
    return data_folder / network / "history"


def _parse_bool(val: str) -> bool:
    clean = val.strip().lower()
    if clean in ("true", "1"):
        return True
    if clean in ("false", "0"):
        return False
    raise ValueError(f"booléen invalide : {val}")


def _parse_row(row: list[str], path: Path, line: int) -> StationRecord | None:
    if len(row) != len(CSV_COLUMNS):
        logger.warning("Fichier '%s', ligne %d : nombre de colonnes incorrect", path, line)
        return None

    try:
        ts = datetime.fromisoformat(row[0].strip())
    except (ValueError, TypeError):
        logger.warning("Fichier '%s', ligne %d : horodatage ISO 8601 invalide", path, line)
        return None

    sid = row[1].strip()
    if not sid:
        logger.warning("Fichier '%s', ligne %d : identifiant de station manquant", path, line)
        return None

    try:
        bikes = int(row[2].strip())
        if bikes < 0:
            raise ValueError
    except ValueError:
        logger.warning("Fichier '%s', ligne %d : nombre de vélos invalide", path, line)
        return None

    try:
        docks = int(row[3].strip())
        if docks < 0:
            raise ValueError
    except ValueError:
        logger.warning("Fichier '%s', ligne %d : nombre d'emplacements invalide", path, line)
        return None

    try:
        is_installed = _parse_bool(row[4])
        is_renting = _parse_bool(row[5])
        is_returning = _parse_bool(row[6])
    except ValueError:
        logger.warning("Fichier '%s', ligne %d : valeur booléenne invalide", path, line)
        return None

    last_reported = None
    rep_str = row[7].strip()
    if rep_str:
        try:
            last_reported = datetime.fromisoformat(rep_str)
        except (ValueError, TypeError):
            logger.warning("Fichier '%s', ligne %d : horodatage last_reported invalide", path, line)
            return None

    return StationRecord(
        timestamp=ts,
        station_id=sid,
        bikes=bikes,
        docks=docks,
        is_installed=is_installed,
        is_renting=is_renting,
        is_returning=is_returning,
        last_reported=last_reported,
    )


def read_history_file(path: Path) -> list[Releve]:
    if not path.is_file():
        logger.warning("Fichier d'historique introuvable : %s", path)
        return []

    try:
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            if header is None:
                return []
            if [col.strip().lower() for col in header] != list(CSV_COLUMNS):
                logger.warning("Fichier '%s' : colonnes obligatoires manquantes dans l'en-tête", path)
                return []

            grouped: dict[datetime, dict[str, StationRecord]] = defaultdict(dict)
            for line_idx, row in enumerate(reader, start=2):
                if not row or not any(field.strip() for field in row):
                    continue
                record = _parse_row(row, path, line_idx)
                if record is None:
                    continue
                if record.station_id in grouped[record.timestamp]:
                    logger.warning(
                        "Fichier '%s', ligne %d : station '%s' en doublon",
                        path,
                        line_idx,
                        record.station_id,
                    )
                    continue
                grouped[record.timestamp][record.station_id] = record

            return [
                Releve(timestamp=ts, stations=stations)
                for ts, stations in sorted(grouped.items(), key=lambda item: item[0])
            ]
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("Impossible de lire le fichier '%s' : %s", path, error)
        return []


def read_history(history_dir: Path) -> list[Releve]:
    if not history_dir.is_dir():
        return []
    releves: list[Releve] = []
    for csv_file in sorted(history_dir.glob("*.csv")):
        releves.extend(read_history_file(csv_file))
    return sorted(releves, key=lambda r: r.timestamp)
