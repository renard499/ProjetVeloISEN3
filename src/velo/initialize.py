"""Préparation locale de la configuration et du dossier d’historique."""

from pathlib import Path

from velo.config import default_settings, load_config, validate_config, write_config


def initialize(
    path: Path, *, force: bool, data_folder: Path | None = None
) -> tuple[Path, bool]:
    """Préparer les dossiers, puis retourner le dossier utilisé et l’état de l’écriture."""
    if path.exists() and not force:
        config = load_config(path)
        settings = None
    else:
        settings = default_settings()
        config = validate_config(settings, relative_to=path.parent)

    folder = (
        data_folder.expanduser().absolute()
        if data_folder is not None
        else config.data_folder
    )
    (folder / "vlille" / "history").mkdir(parents=True, exist_ok=True)
    if settings is not None:
        write_config(path, settings, force=force)
    return folder, settings is not None
