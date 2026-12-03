from pathlib import Path

from velo import cli
from velo.config import Config
from velo.gbfs import StationInformation


def _config(data_folder: Path) -> Config:
    return Config(
        network_name="V’Lille",
        gbfs_url="https://example.test/gbfs.json",
        data_folder=data_folder,
        max_age_days=7,
        interval_seconds=120,
        low_bikes=2,
        low_docks=2,
        refresh_seconds=60,
        log_level="INFO",
    )


def test_status_fetches_and_displays_summary(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setattr(cli, "load_config", lambda _path: _config(tmp_path))
    monkeypatch.setattr(
        cli,
        "fetch_station_status",
        lambda _url: {
            "last_updated": 1_795_689_300,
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
                        "is_installed": False,
                        "is_renting": False,
                        "is_returning": False,
                    },
                ]
            },
        },
    )

    assert cli.main(["status"]) == 0

    output = capsys.readouterr().out
    assert "V’Lille - données du" in output
    assert "Stations en service 1 / 2 hors service 1" in output
    assert "vides 0 pleines 0" in output
    assert "Vélos disponibles 3 places libres 7" in output
    assert "taux de remplissage 30 %" in output
    assert "Lancez velo refresh." in output


def test_station_list_displays_sorted_stations(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(cli, "config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setattr(cli, "load_config", lambda _path: _config(tmp_path))
    monkeypatch.setattr(
        cli,
        "fetch_station_information",
        lambda _url: (
            StationInformation("2", "Vauban"),
            StationInformation("1", "Gare Lille Flandres"),
        ),
    )

    assert cli.main(["station", "list"]) == 0

    output = capsys.readouterr().out
    assert output.index("1 Gare Lille Flandres") < output.index("2 Vauban")
