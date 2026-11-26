from pathlib import Path

import pytest
import yaml

from velo.cli import main
from velo.config import load_config


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def offline_urlopen(*args: object, **kwargs: object) -> None:
        raise OSError("Réseau indisponible")

    monkeypatch.setattr("velo.gbfs.urlopen", offline_urlopen)


@pytest.fixture
def user_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    config = tmp_path / "config" / "config.yaml"
    data = tmp_path / "data"
    monkeypatch.setattr(
        "velo.config.user_config_path", lambda *args, **kwargs: config.parent
    )
    monkeypatch.setattr("velo.config.user_data_path", lambda *args, **kwargs: data)
    return config, data


def test_init_creates_default_config_and_history(
    user_paths: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    path, data = user_paths

    assert main(["init"]) == 0

    config = load_config(path)
    assert config.network_name == "V’Lille"
    assert config.gbfs_url == "https://media.ilevia.fr/opendata/gbfs.json"
    assert config.data_folder == data
    assert config.max_age_days == 7
    assert config.interval_seconds == 120
    assert config.low_bikes == config.low_docks == 2
    assert config.refresh_seconds == 60
    assert config.log_level == "INFO"
    assert (data / "vlille" / "history").is_dir()
    assert "Avertissement" in capsys.readouterr().err


def test_init_keeps_user_settings_and_force_preserves_collected_data(
    user_paths: tuple[Path, Path],
) -> None:
    path, data = user_paths
    path.parent.mkdir()
    text = "data:\n  folder: collecte\ncollect:\n  interval_seconds: 300\n"
    path.write_text(text, encoding="utf-8")

    assert main(["init"]) == 0
    assert path.read_text(encoding="utf-8") == text
    assert load_config(path).interval_seconds == 300
    history = path.parent / "collecte" / "vlille" / "history"
    collected = history / "2026-11-18.csv"
    collected.write_text("timestamp,station_id\n", encoding="utf-8")

    assert main(["init", "--force"]) == 0
    assert load_config(path).interval_seconds == 120
    assert load_config(path).data_folder == data
    assert collected.read_text(encoding="utf-8") == "timestamp,station_id\n"
    assert (data / "vlille" / "history").is_dir()


def test_data_folder_override_applies_to_one_execution(
    user_paths: tuple[Path, Path],
    tmp_path: Path,
) -> None:
    path, data = user_paths
    override = tmp_path / "autre-dossier"

    assert main(["init", "--data-folder", str(override)]) == 0
    assert (override / "vlille" / "history").is_dir()
    assert load_config(path).data_folder == data


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"collect": {"interval_seconds": 59}}, "collect.interval_seconds"),
        ({"dashboard": {"refresh_seconds": 59}}, "dashboard.refresh_seconds"),
        ({"alerts": {"low_bikes": True}}, "alerts.low_bikes"),
        ({"alerts": {"low_docks": -1}}, "alerts.low_docks"),
        ({"refresh": {"max_age_days": -1}}, "refresh.max_age_days"),
        ({"logging": {"level": "incorrect"}}, "logging.level"),
        ({"network": {"name": ""}}, "network.name"),
        (
            {"network": {"gbfs_url": "https://example.test:invalid/"}},
            "network.gbfs_url",
        ),
        ({"data": {"folder": 4}}, "data.folder"),
        ({"collect": []}, "collect"),
        (["section"], "config.yaml"),
    ],
)
def test_init_names_invalid_settings(
    user_paths: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
    settings: object,
    expected: str,
) -> None:
    path, data = user_paths
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(settings), encoding="utf-8")

    assert main(["init"]) == 1
    assert expected in capsys.readouterr().err
    assert not data.exists()


def test_force_recovers_an_invalid_yaml_file(
    user_paths: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    path, _ = user_paths
    path.parent.mkdir()
    path.write_text("collect: [", encoding="utf-8")

    assert main(["init"]) == 1
    assert "YAML invalide" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == "collect: ["
    assert main(["init", "--force"]) == 0
    assert load_config(path).interval_seconds == 120


def test_init_does_not_write_configuration_if_data_folder_is_unusable(
    user_paths: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    path, data = user_paths
    data.touch()

    assert main(["init"]) == 1
    assert "Erreur lors de la préparation des fichiers" in capsys.readouterr().err
    assert not path.exists()
