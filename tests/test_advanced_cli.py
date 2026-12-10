import json
from io import BytesIO
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request

import pytest

from velo.cli import main
from velo.config import load_config
from velo.gbfs import METADATA_FEEDS

LILLE_URL = "https://lille.example.test/gbfs.json"
CAMPUS_URL = "https://campus.example.test/gbfs.json"


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    path = tmp_path / "config.yaml"
    path.write_text(
        f"network:\n  name: V’Lille\n  gbfs_url: {LILLE_URL}\ncollect:\n  interval_seconds: 90\n",
        encoding="utf-8",
    )
    data = tmp_path / "data"
    monkeypatch.setattr("velo.config.user_config_path", lambda *a, **k: tmp_path)
    monkeypatch.setattr("velo.config.user_data_path", lambda *a, **k: data)

    documents = {}
    for root, name, bikes in ((LILLE_URL, "Lille", 3), (CAMPUS_URL, "Campus", 8)):
        base = root.removesuffix("/gbfs.json")
        feeds = (*METADATA_FEEDS, "station_status")
        documents[root] = {
            "data": {
                "fr": {
                    "feeds": [{"name": feed, "url": f"{base}/{feed}"} for feed in feeds]
                }
            }
        }
        documents[f"{base}/system_information"] = {
            "data": {
                "name": name,
                "system_id": name.lower(),
                "timezone": "Europe/Paris",
            }
        }
        documents[f"{base}/vehicle_types"] = {"data": {"vehicle_types": []}}
        documents[f"{base}/station_information"] = {
            "data": {
                "stations": [
                    {
                        "station_id": "1",
                        "name": f"{name} Gare",
                        "lat": 50.63,
                        "lon": 3.06,
                    },
                    {
                        "station_id": "2",
                        "name": f"{name} Parc",
                        "lat": 50.64,
                        "lon": 3.08,
                    },
                    {
                        "station_id": "3",
                        "name": f"{name} Université",
                        "lat": 50.65,
                        "lon": 3.09,
                    },
                ]
            }
        }
        documents[f"{base}/station_status"] = {
            "last_updated": 1794983940,
            "data": {
                "stations": [
                    {
                        "station_id": station_id,
                        "num_bikes_available": available,
                        "num_docks_available": 10 - available,
                        "is_installed": 1 if name == "Campus" else True,
                        "is_renting": 1 if name == "Campus" else True,
                        "is_returning": 1 if name == "Campus" else True,
                    }
                    for station_id, available in (("1", bikes), ("2", 1))
                ]
            },
        }

    def serve(request: Request, *, timeout: float) -> BytesIO:
        if request.full_url not in documents:
            raise URLError("réseau de test indisponible")
        return BytesIO(json.dumps(documents[request.full_url]).encode("utf-8"))

    monkeypatch.setattr("velo.gbfs.urlopen", serve)
    return path, data


def test_network_registry_keeps_legacy_data_and_can_refresh_all(
    workspace: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    config, data = workspace
    assert main(["network", "list"]) == 0
    assert "* vlille" in capsys.readouterr().out
    assert main(["collect", "--once"]) == 0
    (before,) = (data / "vlille" / "history").glob("*.csv")

    assert main(["network", "add", "Campus", CAMPUS_URL]) == 0
    assert all((data / "campus" / f"{feed}.json").exists() for feed in METADATA_FEEDS)
    assert load_config(config).interval_seconds == 90
    capsys.readouterr()

    assert main(["refresh", "--network", "campus"]) == 0
    assert "Campus :" in capsys.readouterr().out
    assert main(["refresh"]) == 0
    output = capsys.readouterr().out
    assert "Campus :" in output and "V’Lille :" in output
    assert main(["refresh", "--network", "vlille", "campus"]) == 0

    assert main(["network", "default", "campus"]) == 0
    assert main(["network", "list"]) == 0
    assert "* campus" in capsys.readouterr().out
    assert main(["collect", "--once"]) == 0
    assert main(["favorites", "add", "1"]) == 0
    assert main(["favorites", "--network", "vlille"]) == 0
    assert "Aucun favori" in capsys.readouterr().out
    assert (data / "campus" / "favorites.json").is_file()
    assert not (data / "vlille" / "favorites.json").exists()
    assert before.is_file()
    assert len(list((data / "campus" / "history").glob("*.csv"))) == 1

    assert main(["query", "--metric", "avg_bikes", "--station", "1"]) == 0
    output = capsys.readouterr().out
    assert "avg_bikes" in output and "8.00" in output
    assert (
        main(
            ["query", "--metric", "avg_bikes", "--station", "1", "--network", "vlille"]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert "avg_bikes" in output and "3.00" in output
    assert main(["network", "remove", "campus"]) == 1
    assert main(["network", "default", "vlille"]) == 0
    assert main(["network", "remove", "campus"]) == 0
    assert (data / "campus" / "favorites.json").is_file()
    assert main(["network", "add", "campus", CAMPUS_URL]) == 1
    assert main(["status", "--network", "campus"]) == 1


def test_failed_registration_preserves_config(workspace: tuple[Path, Path]) -> None:
    config, data = workspace
    before = config.read_bytes()
    assert (
        main(["network", "add", "panne", "https://offline.example.test/gbfs.json"]) == 1
    )
    assert main(["network", "add", "../escape", CAMPUS_URL]) == 1
    assert config.read_bytes() == before
    assert not (data / "panne").exists()


def test_query_plot_and_single_value_fallback(
    workspace: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["collect", "--once"]) == 0
    capsys.readouterr()
    assert (
        main(
            [
                "query",
                "--metric",
                "avg_bikes",
                "empty_rate",
                "--by",
                "station",
                "--plot",
            ]
        )
        == 0
    )
    output = capsys.readouterr()
    assert "Graphique : avg_bikes" in output.out
    assert "Graphique : empty_rate" in output.out
    assert "#" in output.out and "3.00" in output.out
    assert main(["query", "--metric", "avg_bikes", "--plot"]) == 0
    output = capsys.readouterr()
    assert "au moins deux groupes" in output.err
    assert "avg_bikes" in output.out and "2.00" in output.out


def test_map_exports_network_points_with_live_and_historical_colors(
    workspace: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["network", "add", "campus", CAMPUS_URL]) == 0
    capsys.readouterr()
    assert main(["map", "--network", "campus"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["type"] == "FeatureCollection"
    first, second, missing = document["features"]
    assert first["geometry"] == {"type": "Point", "coordinates": [3.06, 50.63]}
    assert first["properties"]["name"] == "Campus Gare"
    assert first["properties"]["value"] == 8
    assert first["properties"]["marker-color"] != second["properties"]["marker-color"]
    assert missing["properties"]["value"] is None
    assert missing["properties"]["marker-color"] == "#808080"

    assert main(["collect", "--once", "--network", "campus"]) == 0
    path = tmp_path / "stations.geojson"
    command = [
        "map",
        "--network",
        "campus",
        "--metric",
        "avg_bikes",
        "--output",
        str(path),
    ]
    assert main(command) == 0
    exported = path.read_text(encoding="utf-8")
    assert json.loads(exported)["features"][0]["properties"]["value"] == 8.0
    assert main(command) == 1
    assert path.read_text(encoding="utf-8") == exported
