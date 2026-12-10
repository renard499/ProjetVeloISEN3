"""Tests de l’interface terminal interactive (TUI) V’Lille."""

import asyncio
import json
from io import BytesIO
from pathlib import Path
from urllib.request import Request

import pytest
from textual.widgets import ContentSwitcher, DataTable, Input, Static

from velo.cli import main
from velo.config import Config, load_config
from velo.favorites_store import add_favorite, load_favorites
from velo.gbfs import Station
from velo.tui import IlleviaApp, filter_stations
from velo.tui import main as tui_main

DISCOVERY_URL = "https://example.test/gbfs.json"
STATUS_URL = "https://example.test/status.json"
STATIONS_URL = "https://example.test/stations.json"


@pytest.fixture
def tui_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Config, dict]:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(f"network:\n  gbfs_url: {DISCOVERY_URL}\n", encoding="utf-8")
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
            }
        },
        STATUS_URL: {
            "last_updated": 1_763_452_800,
            "data": {
                "stations": [
                    {
                        "station_id": "1",
                        "num_bikes_available": 5,
                        "num_docks_available": 15,
                        "is_installed": True,
                        "is_renting": True,
                        "is_returning": True,
                    },
                    {
                        "station_id": "2",
                        "num_bikes_available": 0,
                        "num_docks_available": 20,
                        "is_installed": True,
                        "is_renting": True,
                        "is_returning": True,
                    },
                    {
                        "station_id": "3",
                        "num_bikes_available": 0,
                        "num_docks_available": 0,
                        "is_installed": True,
                        "is_renting": False,
                        "is_returning": False,
                    },
                ]
            },
        },
        STATIONS_URL: {
            "data": {
                "stations": [
                    {
                        "station_id": "1",
                        "name": "Gare Lille Flandres",
                        "lat": 50.6365,
                        "lon": 3.0700,
                    },
                    {
                        "station_id": "2",
                        "name": "République Beaux-Arts",
                        "lat": 50.6309,
                        "lon": 3.0632,
                    },
                    {
                        "station_id": "3",
                        "name": "Vauban",
                        "lat": 50.6330,
                        "lon": 3.0470,
                    },
                ]
            }
        },
    }

    def fake_urlopen(request: Request, *, timeout: float) -> BytesIO:
        return BytesIO(json.dumps(responses[request.full_url]).encode())

    monkeypatch.setattr("velo.gbfs.urlopen", fake_urlopen)
    return load_config(config_file), responses


def test_filter_stations_supports_accents_regex_and_incomplete_patterns() -> None:
    stations = (
        Station("2", "République Beaux-Arts", 50.63, 3.06),
        Station("1", "Gare Lille Flandres", 50.64, 3.07),
    )
    assert [s.station_id for s in filter_stations(stations, "")] == ["1", "2"]
    assert [s.station_id for s in filter_stations(stations, "republique")] == ["2"]
    assert [s.station_id for s in filter_stations(stations, "^gare.*flandres$")] == [
        "1"
    ]
    # Regex incomplète pendant la frappe -> repli en recherche littérale
    assert [s.station_id for s in filter_stations(stations, "Gare[")] == []
    assert [s.station_id for s in filter_stations(stations, "1")] == ["1"]


async def _click_and_wait(pilot: object, app: IlleviaApp, selector: str) -> None:
    await pilot.click(selector)  # type: ignore[attr-defined]
    await pilot.pause()  # type: ignore[attr-defined]
    await app.workers.wait_for_complete()
    await pilot.pause()  # type: ignore[attr-defined]


def test_tui_displays_stations_filters_and_manages_favorites(
    tui_env: tuple[Config, dict],
) -> None:
    config, _ = tui_env
    add_favorite(config.network_folder, "2")

    async def scenario() -> None:
        app = IlleviaApp(config)
        async with app.run_test(size=(110, 32)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            stations = app.query_one("#stations", DataTable)
            favorites = app.query_one("#favorites", DataTable)
            status = app.query_one("#status", Static)

            assert stations.row_count == 3
            assert favorites.row_count == 1
            assert "V’Lille" in str(status.content)

            # Vérifier l'espacement entre les boutons du haut et du bas
            tab_stations = app.query_one("#tab_stations")
            tab_alerts = app.query_one("#tab_alerts")
            assert tab_alerts.region.x > tab_stations.region.right

            rem_fav = app.query_one("#rem_fav")
            collect = app.query_one("#collect")
            assert collect.region.x > rem_fav.region.right

            # Filtrer sur "republique"
            search = app.query_one("#search", Input)
            search.value = "republique"
            await pilot.pause()
            assert stations.row_count == 1

            # Effacer filtre et ajouter la 1ère station ("1" Gare Lille Flandres) aux favoris
            search.value = ""
            await pilot.pause()
            assert stations.row_count == 3
            stations.move_cursor(row=0)
            await pilot.click("#add_fav")
            await pilot.pause()
            assert load_favorites(config.network_folder) == ("2", "1")
            assert favorites.row_count == 2

            # Retirer la station sélectionnée des favoris
            await pilot.click("#rem_fav")
            await pilot.pause()
            assert load_favorites(config.network_folder) == ("2",)
            assert favorites.row_count == 1

    asyncio.run(scenario())


def test_tui_tabs_alerts_collect_history_and_refresh_deltas(
    tui_env: tuple[Config, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    config, responses = tui_env
    add_favorite(config.network_folder, "1")

    async def scenario() -> None:
        app = IlleviaApp(config)
        async with app.run_test(size=(110, 32)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            # Onglet ALERTES
            await pilot.click("#tab_alerts")
            await pilot.pause()
            assert app.query_one("#switcher", ContentSwitcher).current == "view_alerts"
            alerts = app.query_one("#alerts_table", DataTable)
            assert alerts.row_count == 2  # Station 2 vide + Station 3 HS

            # Collecter un relevé puis consulter HISTORIQUE
            await _click_and_wait(pilot, app, "#collect")
            await pilot.click("#tab_history")
            await pilot.pause()
            assert app.query_one("#switcher", ContentSwitcher).current == "view_history"
            assert app.query_one("#periods_table", DataTable).row_count == 1
            assert app.query_one("#query_table", DataTable).row_count == 3

            # Retour STATIONS et actualisation avec variation sur favori #1
            await pilot.click("#tab_stations")
            responses[STATUS_URL]["last_updated"] += 120
            responses[STATUS_URL]["data"]["stations"][0]["num_bikes_available"] = 7
            responses[STATUS_URL]["data"]["stations"][0]["num_docks_available"] = 13
            await _click_and_wait(pilot, app, "#refresh")

            favorites = app.query_one("#favorites", DataTable)
            assert favorites.get_row_at(0)[4] == "+2 / -2"

            # En cas de panne réseau, garder les données existantes et afficher l'erreur
            def broken_fetch(url: str) -> object:
                raise OSError("panne simulée")

            monkeypatch.setattr("velo.tui.fetch_station_information", broken_fetch)
            await _click_and_wait(pilot, app, "#refresh")
            assert app.query_one("#stations", DataTable).row_count == 3
            assert "Erreur réseau" in str(app.query_one("#status", Static).content)

    asyncio.run(scenario())


def test_cli_tui_validates_refresh_and_launches(
    tui_env: tuple[Config, dict],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["tui", "--refresh", "59"]) == 1
    assert "--refresh doit être supérieur ou égal à 60" in capsys.readouterr().err

    called: dict[str, object] = {}

    def fake_run_tui(
        config: Config, *, interval: int, low_bikes: int, low_docks: int
    ) -> int:
        called["interval"] = interval
        called["low_bikes"] = low_bikes
        called["low_docks"] = low_docks
        return 0

    def fake_launch(forwarded: list[str]) -> int:
        called["forwarded"] = list(forwarded)
        return 0

    monkeypatch.setattr("velo.tui.run_tui", fake_run_tui)
    monkeypatch.setattr("velo.tui.launch_in_new_terminal", fake_launch)

    assert (
        main(
            [
                "tui",
                "--here",
                "--refresh",
                "90",
                "--low-bikes",
                "4",
                "--low-docks",
                "3",
            ]
        )
        == 0
    )
    assert called == {"interval": 90, "low_bikes": 4, "low_docks": 3}

    called.clear()
    assert (
        main(
            [
                "tui",
                "--new-window",
                "--refresh",
                "90",
                "--low-bikes",
                "4",
                "--low-docks",
                "3",
                "--network",
                "vlille",
            ]
        )
        == 0
    )
    assert called["forwarded"] == [
        "--refresh",
        "90",
        "--low-bikes",
        "4",
        "--low-docks",
        "3",
        "--network",
        "vlille",
    ]

    called.clear()
    assert tui_main(["--new-window", "--refresh", "120"]) == 0
    assert called["forwarded"] == ["--refresh", "120"]
