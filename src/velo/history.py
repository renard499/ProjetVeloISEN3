"""Lecture, validation et reconstitution des relevés CSV journaliers."""

import csv
import logging
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path

logger = logging.getLogger(__name__)
INVALID_UTF8 = re.compile("[\udc80-\udcff]")
DEFAULT_PERIOD_GAP = timedelta(minutes=10)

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
    """Disponibilité d’une station à l’instant d’un relevé."""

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
        """Appliquer les mêmes conditions que le statut en direct."""
        return self.is_installed and self.is_renting and self.is_returning

    @property
    def is_empty(self) -> bool:
        """Indiquer si une station en service manque de vélos."""
        return self.is_in_service and self.bikes == 0

    @property
    def is_full(self) -> bool:
        """Indiquer si une station en service manque de places."""
        return self.is_in_service and self.bikes > 0 and self.docks == 0


@dataclass(frozen=True)
class Releve:
    """Stations disponibles pour un même instant de collecte."""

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
        """Additionner les vélos disponibles du relevé."""
        return sum(s.bikes for s in self.stations.values())

    @property
    def total_docks(self) -> int:
        """Additionner les places disponibles du relevé."""
        return sum(s.docks for s in self.stations.values())


@dataclass(frozen=True)
class Period:
    """Suite continue de relevés sans interruption."""

    number: int
    releves: tuple[Releve, ...]

    @property
    def start(self) -> datetime:
        """Horodatage du premier relevé."""
        return self.releves[0].timestamp

    @property
    def end(self) -> datetime:
        """Horodatage du dernier relevé."""
        return self.releves[-1].timestamp

    @property
    def duration(self) -> timedelta:
        """Durée totale de la période."""
        return self.end - self.start

    @property
    def count(self) -> int:
        """Nombre de relevés dans la période."""
        return len(self.releves)


def get_history_folder(data_folder: Path, network: str = "vlille") -> Path:
    """Construire le chemin du dossier d’historique du réseau."""
    return data_folder / network / "history"


def _parse_bool(val: str) -> bool:
    clean = val.strip().lower()
    if clean in ("true", "1"):
        return True
    if clean in ("false", "0"):
        return False
    raise ValueError(f"booléen invalide : {val}")


def _parse_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("décalage horaire manquant")
    return timestamp


def _parse_row(row: list[str], path: Path, line: int) -> StationRecord | None:
    if any(INVALID_UTF8.search(field) for field in row):
        logger.warning("Fichier '%s', ligne %d : encodage UTF-8 invalide", path, line)
        return None
    if len(row) != len(CSV_COLUMNS):
        logger.warning(
            "Fichier '%s', ligne %d : nombre de colonnes incorrect", path, line
        )
        return None

    try:
        ts = _parse_timestamp(row[0].strip())
    except ValueError:
        logger.warning(
            "Fichier '%s', ligne %d : horodatage ISO 8601 invalide (décalage horaire requis)",
            path,
            line,
        )
        return None

    sid = row[1].strip()
    if not sid:
        logger.warning(
            "Fichier '%s', ligne %d : identifiant de station manquant", path, line
        )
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
        logger.warning(
            "Fichier '%s', ligne %d : nombre d'emplacements invalide", path, line
        )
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
            last_reported = _parse_timestamp(rep_str)
        except ValueError:
            logger.warning(
                "Fichier '%s', ligne %d : horodatage last_reported invalide (décalage horaire requis)",
                path,
                line,
            )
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
    """Reconstituer les relevés d’un CSV et signaler les lignes illisibles."""
    if not path.is_file():
        logger.warning("Fichier d'historique introuvable : %s", path)
        return []

    try:
        with path.open(encoding="utf-8", errors="surrogateescape", newline="") as f:
            reader = csv.reader(f, strict=True)
            header = next(reader, None)
            if header is None:
                return []
            if [col.strip().lower() for col in header] != list(CSV_COLUMNS):
                logger.warning(
                    "Fichier '%s' : colonnes obligatoires manquantes dans l'en-tête",
                    path,
                )
                return []

            grouped: dict[datetime, dict[str, StationRecord]] = defaultdict(dict)
            while True:
                line_idx = reader.line_num + 1
                try:
                    row = next(reader)
                except StopIteration:
                    break
                except csv.Error as error:
                    logger.warning(
                        "Fichier '%s', ligne %d : CSV invalide (%s)",
                        path,
                        line_idx,
                        error,
                    )
                    continue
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
    except (OSError, csv.Error) as error:
        logger.warning("Impossible de lire le fichier '%s' : %s", path, error)
        return []


def read_history(history_dir: Path) -> list[Releve]:
    """Lire les CSV journaliers et retourner un seul relevé par instant."""
    if not history_dir.is_dir():
        return []
    by_timestamp: dict[datetime, Releve] = {}
    for csv_file in sorted(history_dir.glob("*.csv")):
        for releve in read_history_file(csv_file):
            existing = by_timestamp.get(releve.timestamp)
            if existing is None:
                by_timestamp[releve.timestamp] = releve
                continue
            for station_id, record in releve.stations.items():
                if station_id in existing.stations:
                    logger.warning(
                        "Fichier '%s', relevé %s : station '%s' en doublon",
                        csv_file,
                        releve.timestamp.isoformat(),
                        station_id,
                    )
                else:
                    existing.stations[station_id] = record
    return sorted(by_timestamp.values(), key=lambda r: r.timestamp)


def detect_periods(
    releves: Sequence[Releve], max_gap: timedelta = DEFAULT_PERIOD_GAP
) -> list[Period]:
    """Regrouper les relevés en périodes numérotées selon l’écart maximal."""
    if not releves:
        return []

    ordered = sorted(releves, key=lambda r: r.timestamp)
    groups: list[list[Releve]] = [[ordered[0]]]
    for releve in ordered[1:]:
        if releve.timestamp - groups[-1][-1].timestamp > max_gap:
            groups.append([releve])
        else:
            groups[-1].append(releve)

    return [
        Period(number=idx, releves=tuple(group))
        for idx, group in enumerate(groups, start=1)
    ]


def detect_interruptions(
    releves: Sequence[Releve], max_gap: timedelta = DEFAULT_PERIOD_GAP
) -> list[tuple[datetime, datetime]]:
    """Retourner les coupures entre relevés séparés de plus de ``max_gap``."""
    if len(releves) < 2:
        return []

    ordered = sorted(releves, key=lambda r: r.timestamp)
    return [
        (previous.timestamp, current.timestamp)
        for previous, current in pairwise(ordered)
        if current.timestamp - previous.timestamp > max_gap
    ]
