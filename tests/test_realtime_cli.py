import json
from io import BytesIO
from pathlib import Path
from urllib.request import Request

import pytest

from velo.cli import main
from velo.gbfs import METADATA_FEEDS

DISCOVERY_URL = "https://example.test/gbfs.json"
STATUS_URL = "https://example.test/status.json"
STATIONS_URL = "https://example.test/stations.json"


@pytest.fixture
def realtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict]:
    config = tmp_path / "config.yaml"
    config.write_text(f"network:\n  gbfs_url: {DISCOVERY_URL}\n", encoding="utf-8")
    data = tmp_path / "data"
    monkeypatch.setattr("velo.config.user_config_path", lambda *a, **k: tmp_path)
    monkeypatch.setattr("velo.config.user_data_path", lambda *a, **k: data)
    responses = {
        DISCOVERY_URL: {
            "data": {
                "fr": {
                    "feeds": [
                        {"name": "station_status", "url": STATUS_URL},
                        {"name": "station_information", "url": STATIONS_URL},
                    ]
                }
            },
        },
        STATUS_URL: {
            "last_updated": 0,
            "data": {
                "stations": [
                    {
                        "station_id": "1",
                        "num_bikes_available": 3,
                        "num_docks_available": 7,
                        "is_installed": True,
                        "is_renting": True,
                        "is_returning": True,
                    },
                    {
                        "station_id": "2",
                        "num_bikes_available": 0,
                        "num_docks_available": 0,
                        "is_installed": True,
                        "is_renting": True,
                        "is_returning": False,
                    },
                ]
            },
        },
        STATIONS_URL: {
            "data": {
                "stations": [
                    {"station_id": "2", "name": "Vauban", "lat": 50.6, "lon": 3.1},
                    {
                        "station_id": 1,
                        "name": "Gare Lille Flandres",
                        "lat": 50.6,
                        "lon": 3.1,
                    },
                ]
            }
        },
    }

    def fake_urlopen(request: Request, *, timeout: float) -> BytesIO:
        assert request.get_header("User-agent")
        assert request.get_header("Accept") == "application/json"
        assert timeout > 0
        return BytesIO(json.dumps(responses[request.full_url]).encode())

    monkeypatch.setattr("velo.gbfs.urlopen", fake_urlopen)
    return data, responses


def test_status_fetches_and_displays_summary(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    data, _ = realtime
    assert main(["status"]) == 0

    result = capsys.readouterr()
    assert "V’Lille - données du 01/01/1970 à 01:00" in result.out
    assert "Stations en service 1 / 2 hors service 1" in result.out
    assert "vides 0 pleines 0" in result.out
    assert "Vélos disponibles 3 places libres 7" in result.out
    assert "Taux de remplissage 30 %" in result.out
    assert "Lancez velo refresh." in result.err
    assert "Lancez velo refresh." in (data / "velo.log").read_text(encoding="utf-8")


def test_status_honors_cache_age_override(
    realtime: tuple[Path, dict],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data, _ = realtime
    folder = data / "vlille"
    folder.mkdir(parents=True)
    for feed in METADATA_FEEDS:
        (folder / f"{feed}.json").write_text("{}", encoding="utf-8")
    now = max(path.stat().st_mtime for path in folder.glob("*.json")) + 3600
    monkeypatch.setattr("velo.gbfs.time", lambda: now)

    assert main(["status"]) == 0
    assert "Lancez velo refresh." not in capsys.readouterr().err
    assert main(["status", "--max-age-days", "0"]) == 0
    assert "Lancez velo refresh." in capsys.readouterr().err


def test_station_list_displays_sorted_stations(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["station", "list"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "ID Station",
        "1 Gare Lille Flandres",
        "2 Vauban",
    ]


def test_station_list_rejects_missing_name(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    _, responses = realtime
    del responses[STATIONS_URL]["data"]["stations"][0]["name"]

    assert main(["station", "list"]) == 1
    result = capsys.readouterr()
    assert not result.out
    assert "station.name" in result.err
