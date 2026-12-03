from typing import Self

import pytest

from velo import gbfs


def test_fetch_json_sends_explicit_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResponse:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self) -> bytes:
            return b'{"ok": true}'

    def fake_urlopen(request, *, timeout: float) -> FakeResponse:
        assert request.full_url == "https://example.test/data.json"
        assert request.get_header("User-agent") == "VeloISEN3/0.1 (GBFS client)"
        assert request.get_header("Accept") == "application/json"
        assert timeout == 5
        return FakeResponse()

    monkeypatch.setattr(gbfs, "urlopen", fake_urlopen)

    assert gbfs.fetch_json("https://example.test/data.json", timeout=5) == {
        "ok": True
    }


def test_fetch_station_status_discovers_and_reads_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = {
        "https://example.test/gbfs.json": {
            "data": {
                "en": {
                    "feeds": [
                        {
                            "name": "station_status",
                            "url": "https://example.test/status.json",
                        }
                    ]
                }
            }
        },
        "https://example.test/status.json": {
            "last_updated": 123,
            "data": {"stations": []},
        },
    }
    monkeypatch.setattr(gbfs, "fetch_json", documents.__getitem__)

    result = gbfs.fetch_station_status("https://example.test/gbfs.json")

    assert result == documents["https://example.test/status.json"]


def test_fetch_station_information_validates_and_returns_stations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = {
        "https://example.test/gbfs.json": {
            "data": {
                "fr": {
                    "feeds": [
                        {
                            "name": "station_information",
                            "url": "https://example.test/stations.json",
                        }
                    ]
                }
            }
        },
        "https://example.test/stations.json": {
            "data": {
                "stations": [
                    {"station_id": 42, "name": "Vauban"},
                    {"station_id": "43", "name": "Gare"},
                ]
            }
        },
    }
    monkeypatch.setattr(gbfs, "fetch_json", documents.__getitem__)

    result = gbfs.fetch_station_information("https://example.test/gbfs.json")

    assert result == (
        gbfs.StationInformation("42", "Vauban"),
        gbfs.StationInformation("43", "Gare"),
    )


def test_fetch_station_information_rejects_missing_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documents = {
        "https://example.test/gbfs.json": {
            "data": {
                "fr": {
                    "feeds": [
                        {
                            "name": "station_information",
                            "url": "https://example.test/stations.json",
                        }
                    ]
                }
            }
        },
        "https://example.test/stations.json": {
            "data": {"stations": [{"station_id": "42"}]}
        },
    }
    monkeypatch.setattr(gbfs, "fetch_json", documents.__getitem__)

    with pytest.raises(gbfs.GbfsError, match="station_id et un nom"):
        gbfs.fetch_station_information("https://example.test/gbfs.json")
