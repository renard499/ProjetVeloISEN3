import json
from io import BytesIO, StringIO
from pathlib import Path
from urllib.request import Request

import pytest

from velo.cli import main
from velo.gbfs import METADATA_FEEDS, GBFSError, fetch_station_status
from velo.station_status import StationStatusFeed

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
    assert "V’Lille" in result.out and "01/01/1970 à 01:00" in result.out
    assert "Stations en service" in result.out and "1 / 2" in result.out
    assert (
        "Hors service" in result.out
        and "Vides" in result.out
        and "Pleines" in result.out
    )
    assert "Vélos disponibles" in result.out and "Places libres" in result.out
    assert "Taux de remplissage" in result.out and "30 %" in result.out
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
    output = capsys.readouterr().out
    assert "ID" in output and "Station" in output
    assert "1" in output and "Gare Lille Flandres" in output
    assert "2" in output and "Vauban" in output


def test_station_list_rejects_missing_name(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    _, responses = realtime
    del responses[STATIONS_URL]["data"]["stations"][0]["name"]

    assert main(["station", "list"]) == 1
    result = capsys.readouterr()
    assert not result.out
    assert "station.name" in result.err


def test_station_search_is_partial_case_and_accent_insensitive(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    _, responses = realtime
    responses[STATIONS_URL]["data"]["stations"][1]["name"] = "Gare Lille Flandrès"

    assert main(["station", "search", "lille flandres"]) == 0

    output = capsys.readouterr().out
    assert "1" in output and "Gare Lille Flandrès" in output
    assert "Vauban" not in output


def test_station_search_accepts_regular_expressions(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["station", "search", "^gare.*flandres$"]) == 0

    output = capsys.readouterr().out
    assert "1" in output and "Gare Lille Flandres" in output
    assert "Vauban" not in output


def test_station_search_reports_invalid_regular_expression(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["station", "search", "["]) == 1

    result = capsys.readouterr()
    assert not result.out
    assert "Expression régulière invalide" in result.err


def test_station_search_reports_no_matches(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["station", "search", "inconnu"]) == 0

    assert "Aucune station ne correspond à 'inconnu'." in capsys.readouterr().out


def test_favorites_explains_how_to_add_first_favorite(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["favorites"]) == 0

    assert "velo favorites add <id>" in capsys.readouterr().out


def test_favorites_add_list_and_remove(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    data, _ = realtime

    assert main(["favorites", "add", "1"]) == 0
    assert "ajoutée" in capsys.readouterr().out
    assert (data / "vlille" / "favorites.json").read_text(
        encoding="utf-8"
    ).strip() == '["1"]'

    assert main(["favorites"]) == 0
    output = capsys.readouterr().out
    assert "Gare Lille Flandres" in output and "3" in output and "7" in output
    assert "En service" in output

    assert main(["favorites", "remove", "1"]) == 0
    assert "retirée" in capsys.readouterr().out
    assert main(["favorites"]) == 0
    assert "Aucun favori" in capsys.readouterr().out


def test_favorites_rejects_unknown_and_duplicate_stations(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["favorites", "add", "999"]) == 1
    assert "n'existe pas" in capsys.readouterr().err

    assert main(["favorites", "add", "1"]) == 0
    capsys.readouterr()
    assert main(["favorites", "add", "1"]) == 1
    assert "déjà en favori" in capsys.readouterr().err


def test_favorites_rejects_removing_station_not_in_list(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["favorites", "remove", "1"]) == 1

    assert "n'est pas dans les favoris" in capsys.readouterr().err


def test_favorites_maximum_is_ten(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    data, responses = realtime
    station_rows = responses[STATIONS_URL]["data"]["stations"]
    station_rows.extend(
        {
            "station_id": str(index),
            "name": f"Station {index}",
            "lat": 50.6,
            "lon": 3.1,
        }
        for index in range(3, 12)
    )
    (data / "vlille").mkdir(parents=True)
    (data / "vlille" / "favorites.json").write_text(
        __import__("json").dumps([str(index) for index in range(1, 11)]),
        encoding="utf-8",
    )

    assert main(["favorites", "add", "11"]) == 1

    assert "déjà 10 favoris" in capsys.readouterr().err


def test_alerts_use_inclusive_thresholds_and_exclude_out_of_service(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    _, responses = realtime
    responses[STATUS_URL]["data"]["stations"].extend(
        [
            {
                "station_id": "3",
                "num_bikes_available": 2,
                "num_docks_available": 2,
                "is_installed": True,
                "is_renting": True,
                "is_returning": True,
            },
            {
                "station_id": "4",
                "num_bikes_available": 5,
                "num_docks_available": 2,
                "is_installed": True,
                "is_renting": True,
                "is_returning": True,
            },
        ]
    )
    responses[STATIONS_URL]["data"]["stations"].extend(
        [
            {"station_id": "3", "name": "Bourse", "lat": 50.6, "lon": 3.1},
            {"station_id": "4", "name": "République", "lat": 50.6, "lon": 3.1},
        ]
    )

    assert main(["alerts", "--low-bikes", "3", "--low-docks", "2"]) == 0

    output = capsys.readouterr().out
    assert "Hors service (1)" in output
    assert "Vauban" in output
    assert "Vides ou presque (2)" in output
    assert "Gare Lille Flandres (3 vélos)" in output
    assert "Bourse (2 vélos)" in output
    assert "Pleines ou presque (2)" in output
    assert "Bourse (2 places)" in output
    assert "République (2 places)" in output
    assert "2 Vauban (0 vélos)" not in output


def test_alerts_report_when_no_stations_match_thresholds(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    _, responses = realtime
    station = responses[STATUS_URL]["data"]["stations"][1]
    station["is_installed"] = True
    station["is_renting"] = True
    station["is_returning"] = True
    station["num_bikes_available"] = 5
    station["num_docks_available"] = 5

    assert main(["alerts", "--low-bikes", "0", "--low-docks", "0"]) == 0

    assert "Aucune alerte." in capsys.readouterr().out


def test_search_keeps_regex_character_classes(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["station", "search", r"^\D+$"]) == 0
    output = capsys.readouterr().out
    assert "1" in output and "Gare Lille Flandres" in output


def test_station_show_reports_state_and_availability(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    _, responses = realtime
    assert main(["station", "show", "2"]) == 0
    output = capsys.readouterr().out
    assert "2 Vauban" in output
    assert "Vélos disponibles : 0" in output
    assert "Places libres : 0" in output
    assert "État : Hors service" in output

    responses[STATUS_URL]["data"]["stations"].pop()
    assert main(["station", "show", "2"]) == 0
    assert "Données de disponibilité indisponibles." in capsys.readouterr().out

    assert main(["station", "show", "999"]) == 1
    assert "la station 999 n'existe pas" in capsys.readouterr().err


def test_dashboard_refreshes_keeps_last_frame_and_reports_favorite_deltas(
    realtime: tuple[Path, dict],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data, responses = realtime
    assert main(["favorites", "add", "1"]) == 0
    capsys.readouterr()

    waits: list[float] = []
    fetches: list[str] = []

    def wait(seconds: float) -> None:
        if len(waits) == 2:
            raise KeyboardInterrupt
        waits.append(seconds)

    def fetch(url: str) -> StationStatusFeed:
        fetches.append(url)
        if len(fetches) == 2:
            raise GBFSError("panne simulée")
        if len(fetches) == 3:
            responses[STATUS_URL]["last_updated"] = 120
            station = responses[STATUS_URL]["data"]["stations"][0]
            station["num_bikes_available"] = 5
            station["num_docks_available"] = 5
        return fetch_station_status(url)

    monkeypatch.setattr("velo.realtime.monotonic", lambda: sum(waits))
    monkeypatch.setattr("velo.realtime.sleep", wait)
    monkeypatch.setattr("velo.realtime.fetch_station_status", fetch)
    assert main(["dashboard", "--refresh", "65", "--low-bikes", "4"]) == 130

    result = capsys.readouterr()
    assert waits == [65, 65]
    assert fetches == [DISCOVERY_URL] * 3
    assert result.out.count("Gare Lille Flandres") >= 3
    assert "Vélos" in result.out and "+2" in result.out
    assert "places" in result.out and "-2" in result.out
    assert "3 vélos" in result.out
    assert "Hors service" in result.out and "Vauban" in result.out
    assert "mise à jour impossible (panne simulée)" in result.out
    assert "Prochaine mise à jour dans 65 s." in result.out
    assert "Tableau de bord arrêté." in result.out
    assert "panne simulée" in (data / "velo.log").read_text(encoding="utf-8")


def test_dashboard_rejects_refresh_below_minimum(
    realtime: tuple[Path, dict], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["dashboard", "--refresh", "59"]) == 1
    assert "--refresh doit être supérieur ou égal à 60" in capsys.readouterr().err


def test_dashboard_updates_countdown_in_a_terminal(
    realtime: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Terminal(StringIO):
        def isatty(self) -> bool:
            return True

    output = Terminal()
    waits: list[float] = []

    def wait(seconds: float) -> None:
        if waits:
            raise KeyboardInterrupt
        waits.append(seconds)

    with monkeypatch.context() as terminal:
        terminal.setenv("TERM", "xterm")
        terminal.setattr("velo.realtime.sys.stdout", output)
        terminal.setattr("velo.realtime.monotonic", lambda: sum(waits))
        terminal.setattr("velo.realtime.sleep", wait)
        assert main(["dashboard"]) == 130

    assert waits == [1]
    assert output.getvalue().count("\x1b[2J") == 1
    assert "Prochaine mise à jour dans 60 s." in output.getvalue()
    assert "Prochaine mise à jour dans 59 s." in output.getvalue()
