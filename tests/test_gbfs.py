import csv
import json
import os
from datetime import datetime
from io import BytesIO
from pathlib import Path
from time import time
from urllib.request import Request

import pytest

from velo.cli import main
from velo.collect import CSV_FIELDS
from velo.gbfs import (
    METADATA_FEEDS,
    GBFSError,
    fetch_station_status,
    load_stations,
    metadata_stale,
)

DISCOVERY_URL = "https://example.test/gbfs.json"


@pytest.fixture
def data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(
        "velo.config.user_config_path", lambda *args, **kwargs: tmp_path / "config"
    )
    monkeypatch.setattr(
        "velo.config.user_data_path", lambda *args, **kwargs: tmp_path / "data"
    )
    return tmp_path / "data"


@pytest.fixture
def feeds(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict]:
    payloads = {
        "system_information": {
            "data": {
                "name": "V’Lille",
                "timezone": "Europe/Paris",
                "system_id": "v_lille",
            }
        },
        "station_information": {
            "data": {
                "stations": [
                    {"station_id": "42", "name": "Vauban", "lat": 50.6, "lon": 3.1}
                ]
            }
        },
        "vehicle_types": {
            "data": {
                "vehicle_types": [
                    {
                        "vehicle_type_id": "bike",
                        "form_factor": "bicycle",
                        "propulsion_type": "human",
                    }
                ]
            }
        },
        "station_status": {
            "last_updated": _epoch("2026-11-18T23:59:00+01:00"),
            "data": {
                "stations": [
                    {
                        "station_id": "42",
                        "num_bikes_available": 3,
                        "num_docks_available": 17,
                        "is_installed": True,
                        "is_renting": True,
                        "is_returning": False,
                        "last_reported": _epoch("2026-11-18T23:58:00+01:00"),
                    },
                    {
                        "station_id": "43",
                        "num_bikes_available": 0,
                        "num_docks_available": 12,
                        "is_installed": True,
                        "is_renting": True,
                        "is_returning": True,
                    },
                ]
            },
        },
    }
    urls = {
        f"https://example.test/feeds/{index}": name
        for index, name in enumerate(payloads)
    }

    def urlopen(request: Request, *, timeout: int) -> BytesIO:
        if request.full_url == DISCOVERY_URL:
            payload = {
                "data": {
                    "en": {
                        "feeds": [
                            {"name": name, "url": url} for url, name in urls.items()
                        ]
                    }
                }
            }
        else:
            payload = payloads[urls[request.full_url]]
        return BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr("velo.gbfs.urlopen", urlopen)
    return payloads


def _epoch(date: str) -> int:
    return int(datetime.fromisoformat(date).timestamp())


def test_init_and_refresh_metadata(
    data_folder: Path, feeds: dict[str, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    folder = data_folder / "vlille"

    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0
    assert "OK (1 stations)" in capsys.readouterr().out
    for name in METADATA_FEEDS:
        assert (
            json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
            == feeds[name]
        )
    assert load_stations(folder)[0].name == "Vauban"
    assert not metadata_stale(folder, 7)

    old = time() - 8 * 86_400
    os.utime(folder / "vehicle_types.json", (old, old))
    assert metadata_stale(folder, 7)
    feeds["station_information"]["data"]["stations"][0]["name"] = "Vauban rénovée"
    assert main(["refresh", "--gbfs-url", DISCOVERY_URL]) == 0
    assert "mises à jour le" in capsys.readouterr().out
    assert load_stations(folder)[0].name == "Vauban rénovée"
    assert not metadata_stale(folder, 7)


def test_invalid_metadata_leaves_existing_cache_intact(
    data_folder: Path, feeds: dict[str, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    folder = data_folder / "vlille"
    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0
    original = {path.name: path.read_bytes() for path in folder.glob("*.json")}
    feeds["station_information"]["data"]["stations"][0]["name"] = "Autre nom"
    feeds["vehicle_types"]["data"]["vehicle_types"] = "invalide"

    assert main(["refresh", "--gbfs-url", DISCOVERY_URL]) == 1
    assert "data.vehicle_types" in capsys.readouterr().err
    assert {path.name: path.read_bytes() for path in folder.glob("*.json")} == original


def test_collect_once_writes_csv_and_ignores_duplicates(
    data_folder: Path, feeds: dict[str, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0
    command = ["collect", "--once", "--gbfs-url", DISCOVERY_URL]
    history = data_folder / "vlille" / "history"
    assert main(command) == 0
    assert main(command) == 0
    assert "Relevé déjà enregistré" in capsys.readouterr().err

    path = history / "2026-11-18.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        assert tuple(reader.fieldnames) == CSV_FIELDS
        rows = list(reader)
    assert rows == [
        dict(
            zip(
                CSV_FIELDS,
                (
                    "2026-11-18T23:59:00+01:00",
                    "42",
                    "3",
                    "17",
                    "true",
                    "true",
                    "false",
                    "2026-11-18T23:58:00+01:00",
                ),
                strict=True,
            )
        ),
        dict(
            zip(
                CSV_FIELDS,
                (
                    "2026-11-18T23:59:00+01:00",
                    "43",
                    "0",
                    "12",
                    "true",
                    "true",
                    "true",
                    "",
                ),
                strict=True,
            )
        ),
    ]

    status = feeds["station_status"]
    status["last_updated"] = _epoch("2026-11-18T23:59:59+01:00")
    path.write_bytes(path.read_bytes().rstrip(b"\r\n"))
    assert main(command) == 0
    with path.open(encoding="utf-8", newline="") as stream:
        assert len(list(csv.DictReader(stream))) == 4

    status["last_updated"] = _epoch("2026-11-19T00:00:00+01:00")
    assert main(command) == 0
    assert (history / "2026-11-19.csv").exists()


def test_collect_invalid_status_returns_error_without_csv(
    data_folder: Path, feeds: dict[str, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0
    feeds["station_status"]["data"]["stations"][0]["num_bikes_available"] = -1

    assert main(["collect", "--once", "--gbfs-url", DISCOVERY_URL]) == 1
    assert "num_bikes_available" in capsys.readouterr().err
    assert not list((data_folder / "vlille" / "history").glob("*.csv"))


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr("velo.collect.monotonic", lambda: sum(waits))
    monkeypatch.setattr("velo.collect.sleep", waits.append)
    monkeypatch.setattr(
        "velo.collect.time", lambda: _epoch("2026-11-18T12:00:00+01:00") + sum(waits)
    )
    return waits


def test_periodic_collect_retries_and_stops_at_duration(
    data_folder: Path,
    feeds: dict[str, dict],
    clock: list[float],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0
    attempts: list[float] = []

    def fetch(url: str):
        attempts.append(sum(clock))
        if len(attempts) == 1:
            raise GBFSError("Coupure GBFS simulée")
        return fetch_station_status(url)

    monkeypatch.setattr("velo.collect.fetch_station_status", fetch)
    assert (
        main(
            [
                "collect",
                "--duration",
                "150s",
                "--interval",
                "60",
                "--gbfs-url",
                DISCOVERY_URL,
            ]
        )
        == 0
    )

    assert attempts == [0, 60, 120]
    assert clock == [60, 60, 30]
    output = capsys.readouterr()
    assert "Bilan : 1 relevé enregistré" in output.out
    assert "Coupure GBFS simulée" in output.err
    logfile = (data_folder / "velo.log").read_text(encoding="utf-8")
    assert "WARNING" in logfile and "Coupure GBFS simulée" in logfile
    assert "DEBUG" not in logfile


@pytest.mark.parametrize("receive_duplicate", [False, True])
def test_periodic_collect_without_new_snapshots(
    receive_duplicate: bool,
    data_folder: Path,
    feeds: dict[str, dict],
    clock: list[float],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    options = ["--gbfs-url", DISCOVERY_URL]
    assert main(["init", *options]) == 0
    history = data_folder / "vlille" / "history"
    if receive_duplicate:
        assert main(["collect", "--once", *options]) == 0
    before = {path.name: path.read_bytes() for path in history.glob("*.csv")}
    capsys.readouterr()

    def fetch(url: str):
        if receive_duplicate and clock:
            return fetch_station_status(url)
        raise GBFSError("Flux indisponible")

    monkeypatch.setattr("velo.collect.fetch_station_status", fetch)
    assert main(["collect", "--duration", "130s", *options]) == (
        0 if receive_duplicate else 1
    )

    assert clock == [120, 10]
    output = capsys.readouterr()
    assert "Bilan : 0 relevés enregistrés" in output.out
    assert ("aucun relevé valide reçu" in output.err) is (not receive_duplicate)
    assert {path.name: path.read_bytes() for path in history.glob("*.csv")} == before


def test_collect_until_uses_configured_interval_and_paris_time(
    data_folder: Path, feeds: dict[str, dict], clock: list[float]
) -> None:
    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0

    assert (
        main(["collect", "--until", "2026-11-18 12:03", "--gbfs-url", DISCOVERY_URL])
        == 0
    )
    assert clock == [120, 60]


def test_collect_without_stop_option_prints_summary_after_ctrl_c(
    data_folder: Path,
    feeds: dict[str, dict],
    clock: list[float],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0

    def interrupt(seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("velo.collect.sleep", interrupt)
    assert main(["collect", "--log-level", "debug", "--gbfs-url", DISCOVERY_URL]) == 130
    output = capsys.readouterr()
    assert "Bilan : 1 relevé enregistré" in output.out
    assert "Collecte interrompue." in output.err
    assert "DEBUG Bilan" in (data_folder / "velo.log").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("args", "expected", "option"),
    [
        (["--once", "--duration", "3h"], 2, "--duration"),
        (["--duration", "0m"], 2, "--duration"),
        (["--until", "2026-02-30 12:00"], 2, "--until"),
        (["--until", "2026-03-29 02:30"], 2, "--until"),
        (["--until", "2026-11-18 11:59"], 1, "--until"),
        (["--interval", "59", "--once"], 1, "--interval"),
    ],
)
def test_collect_rejects_invalid_options(
    args: list[str],
    expected: int,
    option: str,
    data_folder: Path,
    feeds: dict[str, dict],
    clock: list[float],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["init", "--gbfs-url", DISCOVERY_URL]) == 0
    command = ["collect", "--gbfs-url", DISCOVERY_URL, *args]
    if expected == 2:
        with pytest.raises(SystemExit) as exit_info:
            main(command)
        assert exit_info.value.code == expected
    else:
        assert main(command) == expected
    assert option in capsys.readouterr().err
    assert not list((data_folder / "vlille" / "history").glob("*.csv"))
