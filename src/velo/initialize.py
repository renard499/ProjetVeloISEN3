"""Préparation locale de la configuration et du dossier d’historique."""

from pathlib import Path

from filelock import FileLock

from velo.config import (
    Config,
    default_settings,
    load_config,
    validate_config,
    write_config,
)


def initialize(
    path: Path,
    *,
    force: bool,
    data_folder: Path | None,
    gbfs_url: str | None,
    network: str | None = None,
) -> tuple[Config, bool]:
    """Préparer les dossiers et retourner la configuration effective."""
    with FileLock(str(path) + ".lock", timeout=10):
        if path.exists() and not force:
            config = load_config(path)
            settings = None
        else:
            settings = default_settings()
            config = validate_config(settings, relative_to=path.parent)

        config = config.select_network(network).with_overrides(
            data_folder=data_folder, gbfs_url=gbfs_url
        )
        (config.network_folder / "history").mkdir(parents=True, exist_ok=True)
        if settings is not None:
            write_config(path, settings, force=force)
    return config, settings is not None
