"""Tests des filtres et requêtes de la commande velo query."""

import argparse
import json
from datetime import date, datetime
from pathlib import Path

import pytest

from velo.cli import main
from velo.config import ConfigError
from velo.history import CSV_COLUMNS, Releve, StationRecord, get_history_folder
from velo.query import (
    QueryFilters,
    compute_metrics,
    count_query_interruptions,
    filter_releves,
    parse_days,
    parse_hours,
    parse_time_bound,
    resolve_time_bounds,
    run_query,
)


def _record(
    ts: str,
    station_id: str,
    bikes: int,
    docks: int,
    *,
    in_service: bool = True,
) -> StationRecord:
    return StationRecord(
        timestamp=datetime.fromisoformat(ts),
        station_id=station_id,
        bikes=bikes,
        docks=docks,
        is_installed=True,
        is_renting=in_service,
        is_returning=in_service,
        last_reported=None,
    )


def _sample_releves() -> list[Releve]:
    # 2026-11-18 = mercredi, 2026-11-19 = jeudi, 2026-11-21 = samedi
    entries = [
        ("2026-11-18T07:30:00+01:00", {"1": (2, 18, True), "2": (0, 20, True)}),
        # Période 2 (écart > 10 min)
        ("2026-11-18T08:30:00+01:00", {"1": (4, 16, True), "2": (20, 0, True)}),
        # Période 3 (écart > 10 min)
        ("2026-11-18T09:15:00+01:00", {"1": (6, 14, True)}),
        # Période 4 à cheval sur minuit (écart > 10 min avec 09:15)
        ("2026-11-18T23:58:00+01:00", {"1": (10, 10, True), "2": (0, 0, False)}),
        ("2026-11-19T00:02:00+01:00", {"1": (8, 12, True), "2": (5, 15, True)}),
        # Période 5 le week-end
        ("2026-11-21T08:10:00+01:00", {"1": (0, 20, True), "2": (10, 10, True)}),
    ]
    return [
        Releve(
            timestamp=datetime.fromisoformat(ts),
            stations={
                sid: _record(ts, sid, bikes, docks, in_service=svc)
                for sid, (bikes, docks, svc) in stations.items()
            },
        )
        for ts, stations in entries
    ]


def test_parse_and_resolve_time_bounds() -> None:
    assert parse_time_bound("2026-11-18") == date(2026, 11, 18)
    dt_space = parse_time_bound("2026-11-18 08:30")
    dt_iso = parse_time_bound("2026-11-18T09:00:00+01:00")
    assert isinstance(dt_space, datetime)
    assert isinstance(dt_iso, datetime)

    start, end = resolve_time_bounds(date(2026, 11, 18), date(2026, 11, 18))
    assert start == datetime.fromisoformat("2026-11-18T00:00:00+01:00")
    assert end == datetime.fromisoformat("2026-11-18T23:59:59.999999+01:00")

    with pytest.raises(ConfigError, match="--from"):
        resolve_time_bounds(dt_iso, dt_space)

    with pytest.raises(argparse.ArgumentTypeError):
        parse_time_bound("2026-03-29 02:30")
    with pytest.raises(argparse.ArgumentTypeError):
        parse_time_bound("18/11/2026")


def test_parse_days() -> None:
    assert parse_days(["weekdays"]) == frozenset({0, 1, 2, 3, 4})
    assert parse_days(["weekend"]) == frozenset({5, 6})
    assert parse_days(["lun,mer", "Fri"]) == frozenset({0, 2, 4})
    assert parse_days(["dimanche"]) == frozenset({6})

    with pytest.raises(ConfigError, match="--days"):
        parse_days(["invalid_day"])
    with pytest.raises(ConfigError, match="--days"):
        parse_days(["lun,"])


def test_parse_hours() -> None:
    assert parse_hours("7-9") == (7, 9)
    assert parse_hours("0-24") == (0, 24)
    assert parse_hours("8") == (8, 9)

    for invalid in ("9-7", "8-8", "0-25", "24", "7h-9h"):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_hours(invalid)


def test_filter_releves_by_date_range_period_days_hours_station() -> None:
    releves = _sample_releves()

    # Sans date ni période : tout l'historique est interrogé
    all_selected = filter_releves(releves, QueryFilters())
    assert len(all_selected) == 6

    # --date
    by_date = filter_releves(releves, QueryFilters(date=date(2026, 11, 19)))
    assert [r.timestamp.isoformat() for r in by_date] == ["2026-11-19T00:02:00+01:00"]

    # --from / --to avec dates et heures
    start, end = resolve_time_bounds(
        parse_time_bound("2026-11-18 08:00"),
        parse_time_bound("2026-11-18 23:58"),
    )
    by_range = filter_releves(releves, QueryFilters(date_from=start, date_to=end))
    assert [r.timestamp.isoformat() for r in by_range] == [
        "2026-11-18T08:30:00+01:00",
        "2026-11-18T09:15:00+01:00",
        "2026-11-18T23:58:00+01:00",
    ]

    # --period (période 4 à cheval sur minuit)
    by_period = filter_releves(releves, QueryFilters(periods=(4,)))
    assert [r.timestamp.isoformat() for r in by_period] == [
        "2026-11-18T23:58:00+01:00",
        "2026-11-19T00:02:00+01:00",
    ]

    # --days et --hours sans date ni période
    by_days_hours = filter_releves(
        releves,
        QueryFilters(days=parse_days(["weekdays"]), hours=parse_hours("7-9")),
    )
    assert [r.timestamp.isoformat() for r in by_days_hours] == [
        "2026-11-18T07:30:00+01:00",
        "2026-11-18T08:30:00+01:00",
    ]

    # --station (exclut les relevés où la station est absente et ne garde qu'elle)
    by_station = filter_releves(releves, QueryFilters(station="2"))
    assert len(by_station) == 5
    assert all(set(r.stations) == {"2"} for r in by_station)


def test_compute_metrics_values() -> None:
    releves = _sample_releves()
    by_station = filter_releves(releves, QueryFilters(station="2"))
    records = [r["2"] for r in by_station]

    # bikes: [0 (empty), 20 (full), 0 (out_of_service), 5, 10] -> avg=7.0
    # docks: [20, 0, 0, 15, 10] -> avg=9.0
    # empty_rate: 1/5 = 0.2 (out_of_service exclu), full_rate: 1/5 = 0.2
    metrics = compute_metrics(
        records, ("avg_bikes", "avg_docks", "empty_rate", "full_rate")
    )
    assert metrics["avg_bikes"] == pytest.approx(7.0)
    assert metrics["avg_docks"] == pytest.approx(9.0)
    assert metrics["empty_rate"] == pytest.approx(0.2)
    assert metrics["full_rate"] == pytest.approx(0.2)


def test_run_query_grouping_and_ranking() -> None:
    releves = _sample_releves()

    by_station = run_query(releves, ("empty_rate", "avg_bikes"), group_by="station")
    assert [row.label for row in by_station] == ["2", "1"]
    assert by_station[0].metrics["empty_rate"] == pytest.approx(0.2)
    assert by_station[0].metrics["avg_bikes"] == pytest.approx(7.0)
    assert by_station[1].metrics["empty_rate"] == pytest.approx(1 / 6)

    top_station = run_query(releves, ("avg_bikes",), group_by="station", top=1)
    assert len(top_station) == 1
    assert top_station[0].label == "2"

    by_hour = run_query(releves, ("avg_bikes",), group_by="hour")
    assert [row.label for row in by_hour] == ["00h", "07h", "08h", "09h", "23h"]

    top_hours = run_query(releves, ("avg_bikes",), group_by="hour", top=2)
    assert [row.label for row in top_hours] == ["08h", "00h"]

    by_weekday = run_query(releves, ("avg_bikes",), group_by="weekday")
    assert [row.label for row in by_weekday] == ["Mercredi", "Jeudi", "Samedi"]

    by_day = run_query(releves, ("avg_bikes",), group_by="day")
    assert [row.label for row in by_day] == [
        "2026-11-18",
        "2026-11-19",
        "2026-11-21",
    ]


def test_run_query_tie_breaking_with_multiple_metrics() -> None:
    ts = "2026-11-18T08:00:00+01:00"
    releves = [
        Releve(
            timestamp=datetime.fromisoformat(ts),
            stations={
                "10": _record(ts, "10", 0, 20),
                "20": _record(ts, "20", 0, 10),
                "30": _record(ts, "30", 5, 15),
            },
        )
    ]
    # empty_rate : 10 et 20 sont à 100%, 30 à 0% -> départage par avg_docks desc
    rows = run_query(releves, ("empty_rate", "avg_docks"), group_by="station")
    assert [row.label for row in rows] == ["10", "20", "30"]


def test_cli_query_filters_and_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = tmp_path / "config" / "config.yaml"
    data = tmp_path / "data"
    monkeypatch.setattr("velo.config.user_config_path", lambda *a, **k: config.parent)
    monkeypatch.setattr("velo.config.user_data_path", lambda *a, **k: data)
    monkeypatch.setattr(
        "velo.gbfs.urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError())
    )

    assert main(["init"]) == 0
    capsys.readouterr()

    # Historique vide -> erreur
    assert main(["query", "--metric", "avg_bikes"]) == 1
    assert "historique vide" in capsys.readouterr().err.lower()

    hist_dir = get_history_folder(data)
    header = ",".join(CSV_COLUMNS)
    (hist_dir / "2026-11-18.csv").write_text(
        f"{header}\n"
        "2026-11-18T07:30:00+01:00,42,2,18,true,true,true,\n"
        "2026-11-18T07:30:00+01:00,43,0,20,true,true,true,\n"
        "2026-11-18T08:30:00+01:00,42,6,14,true,true,true,\n"
        "2026-11-18T23:58:00+01:00,42,10,10,true,true,true,\n",
        encoding="utf-8",
    )
    (hist_dir / "2026-11-19.csv").write_text(
        f"{header}\n2026-11-19T00:02:00+01:00,42,8,12,true,true,true,\n",
        encoding="utf-8",
    )

    # Sans date ni période : tout l'historique avec --station et --hours (comporte une interruption)
    assert (
        main(
            [
                "query",
                "--metric",
                "avg_bikes",
                "empty_rate",
                "--hours",
                "7-9",
                "--station",
                "42",
            ]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert "2 relevés sélectionnés" in captured.out
    assert "Station : 42" in captured.out
    assert "avg_bikes" in captured.out and "4.00" in captured.out
    assert "empty_rate" in captured.out and "0.0%" in captured.out
    assert "1 interruption" in captured.err
    assert "1 interruption" in (data / "velo.log").read_text(encoding="utf-8")

    # Sélection par période sans interruption (période 3 traverse minuit) et --days
    assert (
        main(
            [
                "query",
                "--metric",
                "avg_bikes",
                "avg_docks",
                "--period",
                "3",
                "--days",
                "mercredi",
                "jeudi",
            ]
        )
        == 0
    )
    captured_period = capsys.readouterr()
    assert "2 relevés sélectionnés" in captured_period.out
    assert "avg_bikes" in captured_period.out and "9.00" in captured_period.out
    assert "avg_docks" in captured_period.out and "11.00" in captured_period.out
    assert "interruption" not in captured_period.err

    # Sélection par --date et --from / --to
    assert (
        main(
            [
                "query",
                "--metric",
                "empty_rate",
                "--date",
                "2026-11-18",
                "--from",
                "2026-11-18 07:00",
                "--to",
                "2026-11-18 08:00",
            ]
        )
        == 0
    )
    captured_date = capsys.readouterr()
    assert "1 relevé sélectionné" in captured_date.out
    assert "empty_rate" in captured_date.out and "50.0%" in captured_date.out
    assert "interruption" not in captured_date.err

    # Regroupement par station avec noms en cache et --top
    (data / "vlille" / "station_information.json").write_text(
        json.dumps(
            {
                "data": {
                    "stations": [
                        {"station_id": "42", "name": "Rihour", "lat": 50.6, "lon": 3.0},
                        {
                            "station_id": "43",
                            "name": "Gare Lille Flandres",
                            "lat": 50.6,
                            "lon": 3.0,
                        },
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "query",
                "--metric",
                "empty_rate",
                "avg_bikes",
                "--by",
                "station",
                "--top",
                "1",
            ]
        )
        == 0
    )
    captured_top = capsys.readouterr()
    assert "Résultats par station" in captured_top.out
    assert "43 (Gare Lille Flandres)" in captured_top.out
    assert "empty_rate" in captured_top.out and "100.0%" in captured_top.out
    assert "avg_bikes" in captured_top.out and "0.00" in captured_top.out
    assert "2 interruptions" in captured_top.err

    # Regroupement par journée et heure
    assert main(["query", "--metric", "avg_bikes", "--by", "day"]) == 0
    captured_day = capsys.readouterr()
    assert "2026-11-18" in captured_day.out and "4.50" in captured_day.out
    assert "2026-11-19" in captured_day.out and "8.00" in captured_day.out

    # Sélection vide -> affiche les périodes disponibles et renvoie une erreur
    assert main(["query", "--metric", "avg_bikes", "--station", "999"]) == 1
    empty_station = capsys.readouterr()
    assert not empty_station.out
    assert "aucun relevé" in empty_station.err
    assert "Périodes disponibles :" in empty_station.err
    assert "Période 1 : 18/11/2026 07:30:00 -> 18/11/2026 07:30:00" in empty_station.err
    assert "Période 2 : 18/11/2026 08:30:00 -> 18/11/2026 08:30:00" in empty_station.err
    assert "Période 3 : 18/11/2026 23:58:00 -> 19/11/2026 00:02:00" in empty_station.err

    # Période inexistante -> sélection vide -> affiche les périodes disponibles
    assert main(["query", "--metric", "avg_bikes", "--period", "99"]) == 1
    empty_period = capsys.readouterr()
    assert not empty_period.out
    assert "Périodes disponibles :" in empty_period.err
    assert "Période 3 :" in empty_period.err

    # Bornes inversées -> erreur
    assert (
        main(
            [
                "query",
                "--metric",
                "avg_bikes",
                "--from",
                "2026-11-19",
                "--to",
                "2026-11-18",
            ]
        )
        == 1
    )
    assert "--from" in capsys.readouterr().err

    # Jours invalides -> erreur
    assert main(["query", "--metric", "avg_bikes", "--days", "inconnu"]) == 1
    assert "--days" in capsys.readouterr().err

    # --top invalide -> erreur argparse (code 2)
    with pytest.raises(SystemExit) as exit_info:
        main(["query", "--metric", "avg_bikes", "--by", "station", "--top", "0"])
    assert exit_info.value.code == 2
    assert "--top" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("start", "end", "filters", "expected"),
    [
        (
            "2026-11-18T08:55:00+01:00",
            "2026-11-19T07:05:00+01:00",
            QueryFilters(hours=(7, 9)),
            0,
        ),
        (
            "2026-11-18T08:45:00+01:00",
            "2026-11-19T07:05:00+01:00",
            QueryFilters(hours=(7, 9)),
            1,
        ),
        (
            "2026-11-20T23:54:00+01:00",
            "2026-11-23T00:06:00+01:00",
            QueryFilters(days=parse_days(["weekdays"])),
            0,
        ),
        (
            "2026-11-18T23:54:00+01:00",
            "2026-11-19T00:06:00+01:00",
            QueryFilters(days=parse_days(["weekdays"])),
            1,
        ),
    ],
)
def test_query_interruptions_only_count_continuous_requested_time(
    start: str, end: str, filters: QueryFilters, expected: int
) -> None:
    releves = [Releve(datetime.fromisoformat(value), {}) for value in (start, end)]
    assert count_query_interruptions(releves, filters) == expected


def test_cli_query_available_releves_and_station_gap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = tmp_path / "config" / "config.yaml"
    data = tmp_path / "data"
    monkeypatch.setattr("velo.config.user_config_path", lambda *a, **k: config.parent)
    monkeypatch.setattr("velo.config.user_data_path", lambda *a, **k: data)
    monkeypatch.setattr(
        "velo.gbfs.urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError())
    )

    assert main(["init"]) == 0
    capsys.readouterr()

    hist_dir = get_history_folder(data)
    header = ",".join(CSV_COLUMNS)
    # Période continue pour le réseau, mais station 42 absente entre 08:00 et 08:15
    (hist_dir / "2026-11-18.csv").write_text(
        f"{header}\n"
        "2026-11-18T08:00:00+01:00,42,4,16,true,true,true,\n"
        "2026-11-18T08:05:00+01:00,43,2,18,true,true,true,\n"
        "2026-11-18T08:10:00+01:00,43,3,17,true,true,true,\n"
        "2026-11-18T08:15:00+01:00,42,8,12,true,true,true,\n",
        encoding="utf-8",
    )

    assert main(["query", "--metric", "avg_bikes", "--station", "42"]) == 0
    captured = capsys.readouterr()
    assert "2 relevés sélectionnés" in captured.out
    assert "avg_bikes" in captured.out and "6.00" in captured.out
    assert "1 interruption" in captured.err
