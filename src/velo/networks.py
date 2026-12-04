"""Gestion locale des réseaux et de leur configuration."""

from pathlib import Path

from filelock import FileLock

from velo.config import ConfigError, load_config, make_network, save_networks
from velo.gbfs import refresh_metadata


def register_network(path: Path, name: str, url: str) -> int:
    """Enregistrer un réseau après téléchargement de ses métadonnées."""
    network = make_network(name, url)
    with FileLock(str(path) + ".lock", timeout=10):
        config = load_config(path)
        networks = config.available_networks
        if any(entry.identifier == network.identifier for entry in networks):
            raise ConfigError(f"Le réseau {network.identifier} est déjà enregistré.")
        folder = config.data_folder / network.identifier
        if (folder / "favorites.json").exists() or any(
            (folder / "history").glob("*.csv")
        ):
            raise ConfigError(
                f"Le dossier {folder} contient déjà des données. Choisissez un autre identifiant."
            )
        _, station_count = refresh_metadata(network.gbfs_url, folder)
        save_networks(path, (*networks, network), config.network_id)
    return station_count


def change_network(path: Path, name: str, *, remove: bool) -> str:
    """Retirer un réseau du registre ou en faire le réseau par défaut."""
    with FileLock(str(path) + ".lock", timeout=10):
        config = load_config(path)
        selected = config.select_network(name)
        networks = config.available_networks
        default = selected.network_id
        if remove:
            if selected.network_id == config.network_id:
                raise ConfigError(
                    "Choisissez un autre réseau par défaut avant de retirer celui-ci."
                )
            networks = tuple(
                network
                for network in networks
                if network.identifier != selected.network_id
            )
            default = config.network_id
        save_networks(path, networks, default)
    return selected.network_id
