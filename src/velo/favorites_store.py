"""Stockage local des identifiants de stations favorites."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_FAVORITES = 10


class FavoritesError(ValueError):
    """Liste de favoris invalide ou opération impossible."""


def load_favorites(folder: Path) -> tuple[str, ...]:
    """Lire les identifiants favoris du dossier du réseau."""
    path = folder / "favorites.json"
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ()
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise FavoritesError(f"Impossible de lire les favoris ({error}).") from error

    if (
        not isinstance(content, list)
        or any(not isinstance(item, str) or not item for item in content)
        or len(content) > MAX_FAVORITES
        or len(set(content)) != len(content)
    ):
        raise FavoritesError("Le fichier favorites.json contient une liste invalide.")
    return tuple(content)


def add_favorite(folder: Path, station_id: str) -> tuple[str, ...]:
    """Ajouter un identifiant à la liste et enregistrer le changement."""
    favorites = load_favorites(folder)
    if station_id in favorites:
        raise FavoritesError(f"La station {station_id} est déjà en favori.")
    if len(favorites) >= MAX_FAVORITES:
        raise FavoritesError(
            "La liste contient déjà 10 favoris. Retirez-en un avant d'en ajouter."
        )
    updated = (*favorites, station_id)
    _save_favorites(folder, updated)
    return updated


def remove_favorite(folder: Path, station_id: str) -> tuple[str, ...]:
    """Retirer un identifiant de la liste et enregistrer le changement."""
    favorites = load_favorites(folder)
    if station_id not in favorites:
        raise FavoritesError(f"La station {station_id} n'est pas dans les favoris.")
    updated = tuple(value for value in favorites if value != station_id)
    _save_favorites(folder, updated)
    return updated


def _save_favorites(folder: Path, favorites: tuple[str, ...]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as directory:
        temporary = Path(directory) / "favorites.json"
        temporary.write_text(
            json.dumps(list(favorites), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temporary.replace(folder / "favorites.json")
