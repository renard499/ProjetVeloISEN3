"""Tests de lecture, nettoyage et reconstitution des relevés CSV journaliers."""

import csv
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from velo.cli import main
from velo.history import (
    CSV_COLUMNS,
    Releve,
    detect_interruptions,
    detect_periods,
    get_history_folder,
    read_history,
    read_history_file,
)

SAMPLE_VALID_CSV = """timestamp,station_id,bikes,docks,is_installed,is_renting,is_returning,last_reported
2026-11-18T08:14:00+01:00,42,3,17,true,true,true,2026-11-18T08:13:41+01:00
2026-11-18T08:14:00+01:00,43,0,20,true,true,true,2026-11-18T08:13:50+01:00
2026-11-18T08:16:00+01:00,42,4,16,true,true,true,2026-11-18T08:15:45+01:00
2026-11-18T08:16:00+01:00,43,1,19,true,true,true,2026-11-18T08:15:52+01:00
"""


def test_read_valid_csv(tmp_path: Path) -> None:
    csv_file = tmp_path / "2026-11-18.csv"
    csv_file.write_text(SAMPLE_VALID_CSV, encoding="utf-8", newline="")

    releves = read_history_file(csv_file)
    assert len(releves) == 2

    r1, r2 = releves
    assert r1.timestamp == datetime.fromisoformat("2026-11-18T08:14:00+01:00")
    assert len(r1) == 2
    assert "42" in r1
    assert "43" in r1

    s42 = r1["42"]
    assert s42.station_id == "42"
    assert s42.bikes == 3
    assert s42.docks == 17
    assert s42.is_installed is True
    assert s42.is_renting is True
    assert s42.is_returning is True
    assert s42.is_in_service is True
    assert s42.is_empty is False
    assert s42.is_full is False
    assert s42.last_reported == datetime.fromisoformat("2026-11-18T08:13:41+01:00")

    s43 = r1["43"]
    assert s43.bikes == 0
    assert s43.docks == 20
    assert s43.is_empty is True
    assert s43.is_full is False

    assert r1.total_bikes == 3
    assert r1.total_docks == 37

    assert r2.timestamp == datetime.fromisoformat("2026-11-18T08:16:00+01:00")
    assert r2.total_bikes == 5
    assert r2.total_docks == 35


def test_corrupted_lines_are_ignored_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    csv_file = tmp_path / "2026-11-18.csv"
    corrupt_content = """timestamp,station_id,bikes,docks,is_installed,is_renting,is_returning,last_reported
2026-11-18T08:14:00+01:00,42,3,17,true,true,true,2026-11-18T08:13:41+01:00
invalid_date,43,0,20,true,true,true,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,,5,15,true,true,true,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,44,bad_num,15,true,true,true,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,45,-2,15,true,true,true,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,46,5,-1,true,true,true,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,47,5,15,maybe,true,true,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,48,5,15,true,maybe,true,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,49,5,15,true,true,maybe,2026-11-18T08:13:50+01:00
2026-11-18T08:14:00+01:00,50,5,15,true,true,true,invalid_last_reported
2026-11-18T08:14:00+01:00,51,5,15
2026-11-18T08:14:00+01:00,52,5,15,true,true,true,2026-11-18T08:13:50+01:00,extra_column
2026-11-18T08:14:00+01:00,53,6,14,true,true,true,2026-11-18T08:13:50+01:00
"""
    csv_file.write_text(corrupt_content, encoding="utf-8", newline="")

    with caplog.at_level(logging.WARNING):
        releves = read_history_file(csv_file)

    assert len(releves) == 1
    releve = releves[0]
    assert set(releve.stations.keys()) == {"42", "53"}
    assert releve["42"].bikes == 3
    assert releve["53"].bikes == 6

    assert any("horodatage ISO 8601 invalide" in r.message for r in caplog.records)
    assert any("identifiant de station manquant" in r.message for r in caplog.records)
    assert any("nombre de vélos invalide" in r.message for r in caplog.records)
    assert any("nombre d'emplacements invalide" in r.message for r in caplog.records)
    assert any("valeur booléenne invalide" in r.message for r in caplog.records)
    assert any("horodatage last_reported invalide" in r.message for r in caplog.records)
    assert any("nombre de colonnes incorrect" in r.message for r in caplog.records)


def test_duplicate_station_in_releve_is_skipped_with_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    csv_file = tmp_path / "2026-11-18.csv"
    duplicate_content = """timestamp,station_id,bikes,docks,is_installed,is_renting,is_returning,last_reported
2026-11-18T08:14:00+01:00,42,3,17,true,true,true,2026-11-18T08:13:41+01:00
2026-11-18T08:14:00+01:00,42,5,15,true,true,true,2026-11-18T08:13:41+01:00
"""
    csv_file.write_text(duplicate_content, encoding="utf-8", newline="")

    with caplog.at_level(logging.WARNING):
        releves = read_history_file(csv_file)

    assert len(releves) == 1
    assert releves[0]["42"].bikes == 3
    assert any("station '42' en doublon" in r.message for r in caplog.records)


def test_invalid_header_skips_file_with_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    csv_file = tmp_path / "2026-11-18.csv"
    csv_file.write_text("timestamp,station_id,unknown_column\n", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        releves = read_history_file(csv_file)

    assert releves == []
    assert any("colonnes obligatoires manquantes" in r.message for r in caplog.records)


def test_empty_file_and_missing_file(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("", encoding="utf-8")
    assert read_history_file(empty_csv) == []

    missing_csv = tmp_path / "does_not_exist.csv"
    with caplog.at_level(logging.WARNING):
        assert read_history_file(missing_csv) == []
    assert any("introuvable" in r.message for r in caplog.records)


def test_read_history_across_files_and_midnight(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    hist_dir = get_history_folder(data_dir, "vlille")
    hist_dir.mkdir(parents=True)

    day1 = hist_dir / "2026-11-18.csv"
    day2 = hist_dir / "2026-11-19.csv"

    day1.write_text(
        f"{','.join(CSV_COLUMNS)}\n"
        "2026-11-18T23:58:00+01:00,1,10,10,true,true,true,2026-11-18T23:57:00+01:00\n",
        encoding="utf-8",
        newline="",
    )
    day2.write_text(
        f"{','.join(CSV_COLUMNS)}\n"
        "2026-11-19T00:02:00+01:00,1,9,11,true,true,true,2026-11-19T00:01:00+01:00\n",
        encoding="utf-8",
        newline="",
    )

    releves = read_history(hist_dir)
    assert len(releves) == 2
    assert releves[0].timestamp == datetime.fromisoformat("2026-11-18T23:58:00+01:00")
    assert releves[1].timestamp == datetime.fromisoformat("2026-11-19T00:02:00+01:00")


def test_shared_dummy_fixtures() -> None:
    fixtures_dir = Path(__file__).parent / "data" / "vlille" / "history"
    assert fixtures_dir.is_dir()

    releves = read_history(fixtures_dir)
    assert len(releves) == 4
    for releve in releves:
        assert len(releve) == 3
        assert set(releve.stations.keys()) == {"1", "2", "3"}


@pytest.mark.parametrize(
    ("invalid_row", "warning"),
    [
        (
            b"2026-11-18T08:15:00,43,3,17,true,true,true,",
            "horodatage ISO 8601 invalide",
        ),
        (
            b"2026-11-18T08:15:00+01:00,43,3,17,true,true,true,2026-11-18",
            "horodatage last_reported invalide",
        ),
        (
            b"2026-11-18T08:15:00+01:00,invalid\xff,3,17,true,true,true,",
            "encodage UTF-8 invalide",
        ),
        (b"x" * (csv.field_size_limit() + 1), "CSV invalide"),
        (b'"invalid"extra,43,3,17,true,true,true,', "CSV invalide"),
    ],
)
def test_invalid_line_keeps_other_valid_snapshots(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, invalid_row: bytes, warning: str
) -> None:
    path = tmp_path / "2026-11-18.csv"
    header, first, _, second, *_ = SAMPLE_VALID_CSV.encode().splitlines()
    path.write_bytes(b"\n".join((header, first, invalid_row, second)) + b"\n")

    snapshots = read_history_file(path)

    assert [set(snapshot.stations) for snapshot in snapshots] == [{"42"}, {"42"}]
    assert f"ligne 3 : {warning}" in caplog.text


def test_partial_service_is_not_an_empty_or_full_station(tmp_path: Path) -> None:
    path = tmp_path / "2026-11-18.csv"
    path.write_text(
        f"{','.join(CSV_COLUMNS)}\n2026-11-18T08:14:00+01:00,42,0,0,true,true,false,\n",
        encoding="utf-8",
    )

    station = read_history_file(path)[0]["42"]

    assert not station.is_in_service
    assert not station.is_empty
    assert not station.is_full


def test_read_history_groups_same_instant_across_files(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    header = ",".join(CSV_COLUMNS)
    (tmp_path / "2026-11-18.csv").write_text(
        f"{header}\n2026-11-18T23:58:00+01:00,42,3,17,true,true,true,\n",
        encoding="utf-8",
    )
    (tmp_path / "2026-11-19.csv").write_text(
        f"{header}\n"
        "2026-11-19T00:58:00+02:00,42,5,15,true,true,true,\n"
        "2026-11-19T00:58:00+02:00,43,4,16,true,true,true,\n",
        encoding="utf-8",
    )

    (snapshot,) = read_history(tmp_path)

    assert set(snapshot.stations) == {"42", "43"}
    assert snapshot["42"].bikes == 3
    assert "station '42' en doublon" in caplog.text


def test_detect_periods_across_midnight_and_multiple_in_one_day() -> None:
    assert detect_periods([]) == []
    timestamps = [
        "2026-11-18T08:00:00+01:00",
        "2026-11-18T08:02:00+01:00",
        "2026-11-18T23:58:00+01:00",
        "2026-11-19T00:02:00+01:00",
    ]
    releves = [Releve(datetime.fromisoformat(ts), {}) for ts in timestamps]

    periods = detect_periods(releves)

    assert len(periods) == 2
    assert periods[0].number == 1
    assert periods[0].count == 2
    assert periods[0].duration == timedelta(minutes=2)
    assert periods[1].number == 2
    assert periods[1].count == 2
    assert periods[1].duration == timedelta(minutes=4)


def test_detect_interruptions() -> None:
    assert detect_interruptions([]) == []
    one = [Releve(datetime.fromisoformat("2026-11-18T08:00:00+01:00"), {})]
    assert detect_interruptions(one) == []

    continuous = [
        Releve(datetime.fromisoformat("2026-11-18T23:55:00+01:00"), {}),
        Releve(datetime.fromisoformat("2026-11-19T00:05:00+01:00"), {}),
    ]
    assert detect_interruptions(continuous) == []

    with_gap = [
        Releve(datetime.fromisoformat("2026-11-18T08:00:00+01:00"), {}),
        Releve(datetime.fromisoformat("2026-11-18T08:02:00+01:00"), {}),
        Releve(datetime.fromisoformat("2026-11-18T08:13:00+01:00"), {}),
    ]
    assert detect_interruptions(with_gap) == [
        (
            datetime.fromisoformat("2026-11-18T08:02:00+01:00"),
            datetime.fromisoformat("2026-11-18T08:13:00+01:00"),
        )
    ]


def test_cli_history_empty_and_filtering(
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

    assert main(["history"]) == 0
    assert "velo collect" in capsys.readouterr().out

    hist_dir = get_history_folder(data)
    header = ",".join(CSV_COLUMNS)
    (hist_dir / "2026-11-18.csv").write_text(
        f"{header}\n"
        "2026-11-18T08:00:00+01:00,1,5,15,true,true,true,\n"
        "2026-11-18T08:05:15+01:00,1,6,14,true,true,true,\n"
        "2026-11-18T23:58:00+01:00,1,7,13,true,true,true,\n",
        encoding="utf-8",
    )
    (hist_dir / "2026-11-19.csv").write_text(
        f"{header}\n2026-11-19T00:02:00+01:00,1,8,12,true,true,true,\n",
        encoding="utf-8",
    )

    assert main(["history"]) == 0
    out = capsys.readouterr().out
    assert "Périodes de collecte" in out
    assert "Période 1" in out and "18/11/2026 08:00:00" in out
    assert "18/11/2026 08:05:15" in out and "5m 15s" in out
    assert "Période 2" in out and "18/11/2026 23:58:00" in out
    assert "19/11/2026 00:02:00" in out and "4m" in out

    assert main(["history", "--from", "2026-11-19"]) == 0
    filtered_out = capsys.readouterr().out
    assert "Période 1" not in filtered_out
    assert "Période 2" in filtered_out

    assert main(["history", "--from", "2026-11-19", "--to", "2026-11-18"]) == 1
    assert "--from" in capsys.readouterr().err
