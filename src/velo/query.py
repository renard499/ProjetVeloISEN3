import argparse
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from velo.config import ConfigError
from velo.history import (
    DEFAULT_PERIOD_GAP,
    Period,
    Releve,
    StationRecord,
    detect_interruptions,
    detect_periods,
)

PARIS = ZoneInfo("Europe/Paris")

METRICS: tuple[str, ...] = ("avg_bikes", "avg_docks", "empty_rate", "full_rate")
GROUP_BY_CHOICES: tuple[str, ...] = ("station", "hour", "weekday", "day")

_WEEKDAY_LABELS: tuple[str, ...] = (
    "Lundi",
    "Mardi",
    "Mercredi",
    "Jeudi",
    "Vendredi",
    "Samedi",
    "Dimanche",
)

_DAY_TOKENS: dict[str, frozenset[int]] = {
    "weekdays": frozenset({0, 1, 2, 3, 4}),
    "weekend": frozenset({5, 6}),
    "lun": frozenset({0}),
    "lundi": frozenset({0}),
    "mon": frozenset({0}),
    "monday": frozenset({0}),
    "mar": frozenset({1}),
    "mardi": frozenset({1}),
    "tue": frozenset({1}),
    "tuesday": frozenset({1}),
    "mer": frozenset({2}),
    "mercredi": frozenset({2}),
    "wed": frozenset({2}),
    "wednesday": frozenset({2}),
    "jeu": frozenset({3}),
    "jeudi": frozenset({3}),
    "thu": frozenset({3}),
    "thursday": frozenset({3}),
    "ven": frozenset({4}),
    "vendredi": frozenset({4}),
    "fri": frozenset({4}),
    "friday": frozenset({4}),
    "sam": frozenset({5}),
    "samedi": frozenset({5}),
    "sat": frozenset({5}),
    "saturday": frozenset({5}),
    "dim": frozenset({6}),
    "dimanche": frozenset({6}),
    "sun": frozenset({6}),
    "sunday": frozenset({6}),
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:\d{2}|Z)?$"
)


@dataclass(frozen=True)
class QueryFilters:
    date: date | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    periods: tuple[int, ...] | None = None
    days: frozenset[int] | None = None
    hours: tuple[int, int] | None = None
    station: str | None = None


@dataclass(frozen=True)
class QueryResultRow:
    key: str | int | date
    label: str
    metrics: dict[str, float]
    observation_count: int


def parse_time_bound(value: str) -> date | datetime:
    clean = value.strip()
    if _DATE_RE.fullmatch(clean):
        try:
            return date.fromisoformat(clean)
        except ValueError:
            pass
    elif _DATETIME_RE.fullmatch(clean):
        try:
            parsed = datetime.fromisoformat(clean)
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.utcoffset() is not None:
                return parsed.astimezone(PARIS)
            try:
                local = parsed.replace(tzinfo=PARIS)
                if datetime.fromtimestamp(local.timestamp(), PARIS) == local:
                    return local
            except OverflowError, OSError, ValueError:
                pass
    raise argparse.ArgumentTypeError(
        'date ou date/heure valide attendue en heure de Paris (format "AAAA-MM-JJ" ou "AAAA-MM-JJ HH:MM").'
    )


def resolve_time_bounds(
    bound_from: date | datetime | None,
    bound_to: date | datetime | None,
) -> tuple[datetime | None, datetime | None]:
    start = (
        datetime.combine(bound_from, time.min, tzinfo=PARIS)
        if type(bound_from) is date
        else bound_from
    )
    end = (
        datetime.combine(bound_to, time.max, tzinfo=PARIS)
        if type(bound_to) is date
        else bound_to
    )
    if start is not None and end is not None and start > end:
        raise ConfigError("--from doit être antérieure ou égale à --to.")
    return start, end


def parse_days(tokens: Sequence[str]) -> frozenset[int]:
    selected: set[int] = set()
    parts = [part.strip().lower() for token in tokens for part in token.split(",")]
    if not parts or any(not part for part in parts):
        raise ConfigError("Filtre --days invalide : liste de jours vide.")
    for part in parts:
        mapped = _DAY_TOKENS.get(part)
        if mapped is None:
            raise ConfigError(
                f"Jour invalide dans --days : '{part}'. Utilisez weekdays, weekend ou des noms de jours."
            )
        selected.update(mapped)
    return frozenset(selected)


def parse_hours(value: str) -> tuple[int, int]:
    clean = value.strip()
    range_match = re.fullmatch(r"(\d{1,2})-(\d{1,2})", clean)
    if range_match is not None:
        start, end = int(range_match[1]), int(range_match[2])
        if 0 <= start < end <= 24:
            return start, end
    else:
        single_match = re.fullmatch(r"(\d{1,2})", clean)
        if single_match is not None:
            hour = int(single_match[1])
            if 0 <= hour <= 23:
                return hour, hour + 1
    raise argparse.ArgumentTypeError(
        "plage horaire valide attendue (ex. 7-9 ou 8, avec 0 <= début < fin <= 24)."
    )


def filter_releves(
    releves: list[Releve],
    filters: QueryFilters,
    *,
    periods: list[Period] | None = None,
) -> list[Releve]:
    allowed_timestamps: set[datetime] | None = None
    if filters.periods is not None:
        detected = periods if periods is not None else detect_periods(releves)
        wanted = set(filters.periods)
        allowed_timestamps = {
            releve.timestamp
            for period in detected
            if period.number in wanted
            for releve in period.releves
        }

    result: list[Releve] = []
    for releve in releves:
        if allowed_timestamps is not None and releve.timestamp not in allowed_timestamps:
            continue
        local_ts = releve.timestamp.astimezone(PARIS)
        if filters.date is not None and local_ts.date() != filters.date:
            continue
        if filters.date_from is not None and releve.timestamp < filters.date_from:
            continue
        if filters.date_to is not None and releve.timestamp > filters.date_to:
            continue
        if filters.days is not None and local_ts.weekday() not in filters.days:
            continue
        if filters.hours is not None:
            start_hour, end_hour = filters.hours
            if not (start_hour <= local_ts.hour < end_hour):
                continue

        if filters.station is not None:
            record = releve.stations.get(filters.station)
            if record is None:
                continue
            result.append(
                Releve(
                    timestamp=releve.timestamp,
                    stations={filters.station: record},
                )
            )
        elif releve.stations:
            result.append(releve)
    return result


def count_query_interruptions(releves: Sequence[Releve], filters: QueryFilters) -> int:
    """Compter les coupures qui dépassent le seuil dans les créneaux demandés."""
    gaps = detect_interruptions(releves)
    if filters.days is None and filters.hours is None:
        return len(gaps)

    return sum(
        _gap_in_requested_windows(start, end, filters) for start, end in gaps
    )


def _gap_in_requested_windows(
    start: datetime, end: datetime, filters: QueryFilters
) -> bool:
    first_day = start.astimezone(PARIS).date().toordinal()
    last_day = end.astimezone(PARIS).date().toordinal()
    start, end = start.astimezone(UTC), end.astimezone(UTC)
    first_hour, last_hour = filters.hours or (0, 24)
    segment_start = last_end = start
    for ordinal in range(first_day, last_day + 1):
        day = date.fromordinal(ordinal)
        if filters.days is not None and day.weekday() not in filters.days:
            continue
        midnight = datetime.combine(day, time.min, tzinfo=PARIS)
        window_start = (midnight + timedelta(hours=first_hour)).astimezone(UTC)
        window_end = (
            end
            if day == date.max and last_hour == 24
            else (midnight + timedelta(hours=last_hour)).astimezone(UTC)
        )
        overlap_start = max(start, window_start)
        overlap_end = min(end, window_end)
        if overlap_start >= overlap_end:
            continue
        if overlap_start != last_end:
            segment_start = overlap_start
        if overlap_end - segment_start > DEFAULT_PERIOD_GAP:
            return True
        last_end = overlap_end
    return False


def compute_metrics(
    records: Sequence[StationRecord], metrics: Sequence[str]
) -> dict[str, float]:
    if not records:
        raise ValueError("Aucune observation de station disponible pour le calcul.")
    count = len(records)
    results: dict[str, float] = {}
    for metric in metrics:
        if metric == "avg_bikes":
            results[metric] = sum(r.bikes for r in records) / count
        elif metric == "avg_docks":
            results[metric] = sum(r.docks for r in records) / count
        elif metric == "empty_rate":
            results[metric] = sum(r.is_empty for r in records) / count
        elif metric == "full_rate":
            results[metric] = sum(r.is_full for r in records) / count
        else:
            raise ValueError(f"Métrique inconnue : {metric}")
    return results


def _group_key_and_label(
    releve: Releve, record: StationRecord, group_by: str
) -> tuple[str | int | date, str]:
    if group_by == "station":
        return record.station_id, record.station_id
    local_ts = releve.timestamp.astimezone(PARIS)
    if group_by == "hour":
        return local_ts.hour, f"{local_ts.hour:02d}h"
    if group_by == "weekday":
        weekday = local_ts.weekday()
        return weekday, _WEEKDAY_LABELS[weekday]
    if group_by == "day":
        day = local_ts.date()
        return day, day.isoformat()
    raise ValueError(f"Regroupement inconnu : {group_by}")


def run_query(
    releves: Sequence[Releve],
    metrics: Sequence[str],
    *,
    group_by: str | None = None,
    top: int | None = None,
) -> list[QueryResultRow]:
    unique_metrics = tuple(dict.fromkeys(metrics))
    if not unique_metrics:
        raise ValueError("Au moins une métrique est requise.")
    if group_by is not None and group_by not in GROUP_BY_CHOICES:
        raise ValueError(f"Regroupement inconnu : {group_by}")
    if top is not None and top < 1:
        raise ValueError("--top doit être supérieur ou égal à 1.")

    if group_by is None:
        records = [
            record for releve in releves for record in releve.stations.values()
        ]
        if not records:
            return []
        return [
            QueryResultRow(
                key="global",
                label="global",
                metrics=compute_metrics(records, unique_metrics),
                observation_count=len(records),
            )
        ]

    grouped: dict[str | int | date, list[StationRecord]] = defaultdict(list)
    labels: dict[str | int | date, str] = {}
    for releve in releves:
        for record in releve.stations.values():
            key, label = _group_key_and_label(releve, record, group_by)
            grouped[key].append(record)
            labels[key] = label

    rows = [
        QueryResultRow(
            key=key,
            label=labels[key],
            metrics=compute_metrics(records, unique_metrics),
            observation_count=len(records),
        )
        for key, records in grouped.items()
    ]

    if group_by == "station" or top is not None:
        rows.sort(
            key=lambda row: (
                *(-row.metrics[metric] for metric in unique_metrics),
                row.key,
            )
        )
    else:
        rows.sort(key=lambda row: row.key)

    if top is not None:
        return rows[:top]
    return rows


def format_metric_value(metric: str, value: float) -> str:
    if metric in ("empty_rate", "full_rate"):
        return f"{value * 100:.1f}%"
    return f"{value:.2f}"
