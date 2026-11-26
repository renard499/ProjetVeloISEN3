"""Chargement, validation et écriture de la configuration YAML."""

from dataclasses import dataclass, replace
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import yaml
from platformdirs import user_config_path, user_data_path

type Settings = dict[str, dict[str, object]]

LOG_LEVELS = ("NOTSET", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class ConfigError(ValueError):
    """Réglage ou fichier de configuration invalide."""


@dataclass(frozen=True)
class Config:
    """Réglages utilisés par les commandes Vélo."""

    network_name: str
    gbfs_url: str
    data_folder: Path
    max_age_days: int
    interval_seconds: int
    low_bikes: int
    low_docks: int
    refresh_seconds: int
    log_level: str

    @property
    def network_folder(self) -> Path:
        """Retourner le dossier du réseau V’Lille."""
        return self.data_folder / "vlille"

    def with_overrides(
        self, *, data_folder: Path | None, gbfs_url: str | None
    ) -> Config:
        """Appliquer les options de l’exécution sans modifier le YAML."""
        return replace(
            self,
            data_folder=(
                data_folder.expanduser().absolute()
                if data_folder is not None
                else self.data_folder
            ),
            gbfs_url=_gbfs_url(gbfs_url) if gbfs_url is not None else self.gbfs_url,
        )


def config_path() -> Path:
    """Retourner le chemin du fichier de configuration de l’utilisateur."""
    return user_config_path("velo", appauthor=False, roaming=True) / "config.yaml"


def default_settings() -> Settings:
    """Charger les réglages fournis et le dossier de données de la plateforme."""
    defaults: Settings = yaml.safe_load(
        files("velo").joinpath("defaults.yaml").read_text(encoding="utf-8")
    )
    defaults["data"] = {"folder": str(user_data_path("velo", appauthor=False))}
    return defaults


def load_config(path: Path) -> Config:
    """Lire un fichier utilisateur et compléter les réglages absents."""
    try:
        with path.open(encoding="utf-8") as stream:
            user_settings = yaml.safe_load(stream)
    except FileNotFoundError as error:
        raise ConfigError(
            f"Configuration introuvable ({path}). Lancez velo init."
        ) from error
    except (UnicodeError, yaml.YAMLError) as error:
        raise ConfigError(f"YAML invalide dans {path}.") from error

    if user_settings is None:
        user_settings = {}
    if not isinstance(user_settings, dict):
        raise ConfigError("config.yaml doit contenir des sections de réglages.")
    settings = default_settings()
    for section, values in settings.items():
        if section in user_settings:
            overrides = user_settings[section]
            if not isinstance(overrides, dict):
                raise ConfigError(f"{section} doit contenir des réglages.")
            values.update(overrides)
    return validate_config(settings, relative_to=path.parent)


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ConfigError(f"{name} doit être un texte non vide.")
    return value.strip()


def _integer(value: object, name: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ConfigError(f"{name} doit être un entier supérieur ou égal à {minimum}.")
    return value


def _gbfs_url(value: object) -> str:
    url = _text(value, "network.gbfs_url")
    try:
        parsed_url = urlsplit(url)
        _ = parsed_url.port  # Vérifie aussi les ports invalides.
        if (
            parsed_url.scheme in {"http", "https"}
            and parsed_url.hostname
            and not any(character.isspace() for character in url)
        ):
            return url
    except ValueError:
        pass
    raise ConfigError("network.gbfs_url doit être une URL HTTP ou HTTPS valide.")


def validate_config(settings: Settings, *, relative_to: Path) -> Config:
    """Valider des réglages complets et résoudre le chemin de données."""
    data_folder = _text(settings["data"]["folder"], "data.folder")
    try:
        folder = relative_to / Path(data_folder).expanduser()
    except RuntimeError as error:
        raise ConfigError(
            f"data.folder contient un chemin utilisateur inconnu ({data_folder})."
        ) from error
    level = _text(settings["logging"]["level"], "logging.level").upper()
    if level not in LOG_LEVELS:
        raise ConfigError("logging.level doit être un niveau de journalisation Python.")
    return Config(
        network_name=_text(settings["network"]["name"], "network.name"),
        gbfs_url=_gbfs_url(settings["network"]["gbfs_url"]),
        data_folder=folder,
        max_age_days=_integer(
            settings["refresh"]["max_age_days"], "refresh.max_age_days", 0
        ),
        interval_seconds=_integer(
            settings["collect"]["interval_seconds"], "collect.interval_seconds", 60
        ),
        low_bikes=_integer(settings["alerts"]["low_bikes"], "alerts.low_bikes", 0),
        low_docks=_integer(settings["alerts"]["low_docks"], "alerts.low_docks", 0),
        refresh_seconds=_integer(
            settings["dashboard"]["refresh_seconds"], "dashboard.refresh_seconds", 60
        ),
        log_level=level,
    )


def write_config(path: Path, settings: Settings, *, force: bool) -> None:
    """Écrire les réglages, en remplaçant le fichier si demandé."""
    content = yaml.safe_dump(settings, allow_unicode=True, sort_keys=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not force:
        stream = path.open("x", encoding="utf-8")
        try:
            with stream:
                stream.write(content)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return

    with TemporaryDirectory(dir=path.parent) as directory:
        temporary_path = Path(directory) / path.name
        temporary_path.write_text(content, encoding="utf-8")
        temporary_path.replace(path)
